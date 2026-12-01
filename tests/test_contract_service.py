from src.contract_service import ShipmentEvent, ProofOfDelivery, sign_delivery_contract


def test_delivered_order_with_proof_becomes_signed(monkeypatch):
    monkeypatch.setenv("INFRAI_BUCKET", "storefront-contracts")
    event = ShipmentEvent("ORD-1001", "delivered", (ProofOfDelivery("pod.pdf", "cGRm"),), ())

    class FakeClient:
        def sign_pdf(self, pdf, cert_pem, key_pem):
            return {"data": {"pdf": "c2lnbmVk"}}

        def put_object(self, bucket, key, data_base64):
            assert (bucket, key, data_base64) == ("storefront-contracts", "contracts/ORD-1001.pdf", "c2lnbmVk")
            return {"ok": True}

        def presign_get(self, bucket, key):
            return {"data": {"url": "https://download.example/contracts/ORD-1001.pdf"}}

    result = sign_delivery_contract(event, FakeClient(), "cert", "key")
    assert result["state"] == "signed"
    assert result["object_key"] == "contracts/ORD-1001.pdf"
