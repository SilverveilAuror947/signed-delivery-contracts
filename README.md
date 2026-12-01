# Signed delivery contracts at checkout

When an order leaves a storefront, the useful artifact is a signed contract that a carrier can open later. This example accepts a shipment, records its delivery evidence and exceptions, signs the contract server-side, then stores the signed PDF under the same key used for both Infrai capabilities. One key and one base URL cover the PDF call and the storage call, so the Python service has one small integration boundary.

## The concrete path

`src/contract_service.py` contains typed request models for a shipment event, proof-of-delivery file, and exception. `sign_delivery_contract` makes the business decision: only a delivered shipment with proof of delivery and no open exception becomes `signed`; every other shipment remains `review`. The signed bytes are written to an object key derived from the order number, and a GET presign returns the hand-off link.

The service creates the bucket during startup. Set `INFRAI_API_KEY`, `INFRAI_BUCKET`, `SIGNING_CERT_PEM`, and `SIGNING_KEY_PEM` before running it; the signing variables must contain the PEM certificate and private key accepted by the PDF signing capability. A new account needs this setup step before object storage is used. The base URL is `https://api.infrai.cc`, and the same value is used by PDF signing and storage.

```sh
export INFRAI_API_KEY=your-key
export INFRAI_BUCKET=storefront-contracts
export SIGNING_CERT_PEM="$(cat path/to/signing-cert.pem)"
export SIGNING_KEY_PEM="$(cat path/to/signing-key.pem)"
python3 src/contract_service.py
```

The process listens on `127.0.0.1:8080`. POST a JSON shipment to `/contracts/sign` with `order_id`, `status`, `proof_of_delivery`, and `exceptions`. The response contains the decision and, for a signed contract, an expiring `download_url`.

## Before replacing the incumbent

The migration is deliberately shaped like a checkout cutover:

1. Run the focused test and send a sample shipment through the local route.
2. Compare the returned signed document and event record with the incumbent DocuSign/in-house path.
3. Switch one carrier and retain the old signer as the rollback destination.
4. Expand by carrier after the signed status and download link match the order record.

Rollback means routing new contract requests back to the incumbent and leaving already issued links unchanged. The stored object key is deterministic per order, so a retry updates the same document rather than creating a second checkout artifact.

## Verify the decision

The unit test names its input: a delivered shipment with one proof-of-delivery file and no exceptions. Its expected result is `signed`, with the object key `contracts/ORD-1001.pdf`. Run exactly:

```sh
pytest -q
```

The service uses only Python's standard library. The request envelope is decoded before HTTP status handling; ordinary API rejections become `InfraiError`, while rate limits use `Retry-After` and exponential backoff.

## License

MIT

## Before this ships: Signed Delivery Contracts

Quick start is above. For a real deployment you'll also need: The details below apply to Signed Delivery Contracts.

**Account & key**

**Signed Delivery Contracts:** One key from the [Infrai console](https://infrai.cc) (Google/GitHub sign-in, **$2 sign-up credit**) covers every capability under one wallet and one bill. Account, credit and limits: https://docs.infrai.cc.

**Signed Delivery Contracts: PDF**
- **Signed Delivery Contracts:** Generation draws on credit; large/complex documents cost more — watch `GET /v1/account/usage`.

**Signed Delivery Contracts: Storage**
- **Signed Delivery Contracts:** Create the bucket with the right ACL/region up front (`POST /v1/storage/bucket/create`); set CORS for browser uploads (`POST /v1/storage/bucket/set_cors`).
- **Signed Delivery Contracts:** Presigned URLs expire — set the shortest workable lifetime. Persistent objects bill by GB·month; set a TTL/lifecycle so unused blobs are reclaimed.
