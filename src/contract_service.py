from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


class InfraiError(RuntimeError):
    def __init__(self, code: str, detail: Any, status: int):
        super().__init__(f"Infrai request rejected: {code}")
        self.code = code
        self.detail = detail
        self.status = status


class InfraiClient:
    def __init__(self, api_key: str, base_url="https://api.infrai.cc"):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = None if body is None else json.dumps(body).encode()
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        for attempt in range(4):
            req = Request(self.base_url + path, data=payload, headers=headers, method=method)
            try:
                with urlopen(req, timeout=30) as response:
                    status = response.status
                    raw = response.read()
                    env = json.loads(raw.decode())
            except HTTPError as exc:
                status = exc.code
                raw = exc.read()
                env = json.loads(raw.decode())
                if status == 429 and attempt < 3:
                    retry_after = exc.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after else 2**attempt
                    time.sleep(delay)
                    continue
                raise InfraiError(env.get("error", {}).get("code", "HTTP_ERROR"), env.get("error"), status)
            except URLError as exc:
                raise RuntimeError(f"transport failed: {exc.reason}") from exc
            if not env.get("ok"):
                error = env.get("error", {})
                raise InfraiError(error.get("code", "REQUEST_REJECTED"), error, status)
            return env
        raise RuntimeError("request retry limit reached")

    def create_bucket(self, name: str) -> dict[str, Any]:
        return self.request("POST", "/v1/storage/bucket/create", {"name": name})

    def sign_pdf(self, pdf: str, cert_pem: str, key_pem: str) -> dict[str, Any]:
        return self.request("POST", "/v1/pdf/sign", {"pdf": pdf, "cert_pem": cert_pem, "key_pem": key_pem, "reason": "Delivery contract"})

    def put_object(self, bucket: str, key: str, data_base64: str) -> dict[str, Any]:
        return self.request("PUT", f"/v1/storage/object/put/{quote(bucket, safe='')}/{quote(key, safe='')}", {"data_base64": data_base64})

    def presign_get(self, bucket: str, key: str) -> dict[str, Any]:
        return self.request("POST", f"/v1/storage/object/presign/{quote(bucket, safe='')}/{quote(key, safe='')}", {"op": "get", "expires_seconds": 3600})


@dataclass(frozen=True)
class ProofOfDelivery:
    filename: str
    content_base64: str


@dataclass(frozen=True)
class ShipmentEvent:
    order_id: str
    status: str
    proof_of_delivery: tuple[ProofOfDelivery, ...]
    exceptions: tuple[str, ...]


def sign_delivery_contract(event: ShipmentEvent, client: InfraiClient, cert_pem: str, key_pem: str) -> dict[str, Any]:
    if event.status != "delivered" or not event.proof_of_delivery or event.exceptions:
        return {"state": "review", "order_id": event.order_id, "object_key": None}
    event_text = json.dumps(asdict(event), separators=(",", ":"))
    pdf_body = event_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 10 Tf 36 756 Td ({pdf_body}) Tj ET\nendstream".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream) - len(b'endstream')} >>\nstream\n".encode() + stream,
    ]
    pdf_bytes = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf_bytes))
        pdf_bytes.extend(f"{index} 0 obj\n".encode())
        pdf_bytes.extend(obj)
        pdf_bytes.extend(b"\nendobj\n")
    xref_offset = len(pdf_bytes)
    pdf_bytes.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f ".encode())
    pdf_bytes.extend(b"\n")
    for offset in offsets[1:]:
        pdf_bytes.extend(f"{offset:010d} 00000 n ".encode())
        pdf_bytes.extend(b"\n")
    pdf_bytes.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode())
    pdf = base64.b64encode(pdf_bytes).decode()
    signed = client.sign_pdf(pdf, cert_pem, key_pem)
    signed_pdf = signed["data"]["pdf"]
    object_key = f"contracts/{event.order_id}.pdf"
    client.put_object(os.environ["INFRAI_BUCKET"], object_key, signed_pdf)
    link = client.presign_get(os.environ["INFRAI_BUCKET"], object_key)["data"]["url"]
    return {"state": "signed", "order_id": event.order_id, "object_key": object_key, "download_url": link}


def event_from_json(payload: dict[str, Any]) -> ShipmentEvent:
    proofs = tuple(ProofOfDelivery(p["filename"], p["content_base64"]) for p in payload["proof_of_delivery"])
    return ShipmentEvent(payload["order_id"], payload["status"], proofs, tuple(payload.get("exceptions", [])))


class ContractHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/contracts/sign":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        event = event_from_json(json.loads(self.rfile.read(length)))
        client = InfraiClient(os.environ["INFRAI_API_KEY"])
        result = sign_delivery_contract(event, client, os.environ["SIGNING_CERT_PEM"], os.environ["SIGNING_KEY_PEM"])
        encoded = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(encoded)


def main() -> None:
    client = InfraiClient(os.environ["INFRAI_API_KEY"])
    os.environ.setdefault("INFRAI_BUCKET", "storefront-contracts")
    client.create_bucket(os.environ["INFRAI_BUCKET"])
    HTTPServer(("127.0.0.1", 8080), ContractHandler).serve_forever()


if __name__ == "__main__":
    main()
