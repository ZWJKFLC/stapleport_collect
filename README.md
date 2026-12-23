# Stapleport Collect for ERPNext

Send a [Payment Request](https://docs.frappe.io/erpnext/payment-request) for the full balance of a submitted Sales Invoice. The customer opens a hosted checkout from the email. In live mode the app calls ERPNext's native payment workflow after verifying both a signed notification and a fresh order query. ERPNext records a Payment Entry in the invoice currency.

[Try the standalone sandbox](https://zwjkflc.github.io/collect-checkout/) • [Deploy the interactive checkout](https://github.com/ZWJKFLC/collect-checkout/tree/main/checkout)

The demo uses its own sample order and public test chain. Your store needs its own gateway. Never give this app a wallet private key or seed phrase.

| Mode | Wallet payment | ERPNext result |
| --- | --- | --- |
| `sp-testnet` (default) | Native USDSP on Stapleport Testnet, chain 78756 | `test_paid` has `status=0`. No callback, Payment Entry or fulfillment. |
| `bsc` | USDT on BNB Smart Chain, chain 56, BNB for gas | Requires a valid callback and a matching `paid` query with `status=1`. |

## Install

Use MariaDB and matching major versions of Frappe, ERPNext and [Frappe Payments](https://github.com/frappe/payments). These are the combinations used for local testing.

| Frappe | ERPNext | Payments | Python | Inward request ready for checkout |
| --- | --- | --- | --- | --- |
| 15.131.1 | 15.129.3 | 15.0.1 | 3.12 | Initiated |
| 16.67.1 | 16.64.0 | 16.0.2 | 3.14 | Requested |

On managed hosting, confirm that the operator supports the dependencies, secure private site configuration, outbound HTTPS and the public callback routes below. A separate Collect EPay gateway is required. These instructions describe a self-managed Bench. Frappe Cloud installation has not been verified.

Back up the site first. Run from the Bench directory, replacing `store.example.org` with the site name. For v15, change the Payments branch to `version-15`. Skip the first two steps if Payments is already installed.

```sh
bench get-app --branch version-16 https://github.com/frappe/payments
bench --site store.example.org install-app payments
bench get-app https://github.com/ZWJKFLC/stapleport_collect
bench --site store.example.org install-app stapleport_collect
bench --site store.example.org migrate
bench --site store.example.org list-apps
```

The app registers **Stapleport Collect** as a Payment Gateway. Configure it on the server. Keep secrets out of Desk, source control, browser code, command history and logs.

## Configure a test site

1. Run the current Collect EPay release with the [interactive gateway](https://github.com/ZWJKFLC/collect-checkout/tree/main/checkout). Use the gateway's test network, a new merchant ID, a random shared secret, an isolated database and a test treasury. Enable the hosted payment pages, `POST /mapi.php`, `POST /api.php` and `GET /fx/eur`.
2. Merge these settings into `sites/store.example.org/site_config.json`. Use canonical, lower-case HTTPS origins on port 443 without trailing slashes. Match the gateway's `EPAY_ORIGIN`, `EPAY_PID` and `EPAY_NETWORK`.

```json
{
  "host_name": "https://store.example.org",
  "stapleport_collect": {
    "origin": "https://pay.example.org",
    "pid": "403",
    "network": "sp-testnet"
  }
}
```

3. Use the host's private configuration mechanism to add `key` inside the site's `stapleport_collect` object. Set it to the gateway's `EPAY_KEY`, using 32 random bytes encoded as 64 hex characters. Restrict access to site configuration and backups. If the key is present but invalid, checkout fails. If the field is absent, the app reads `STAPLEPORT_EPAY_KEY` from the process environment for existing dedicated deployments. A process variable is shared across sites. Use it only on a dedicated Bench for a single merchant and environment. Restart the web process and workers after configuration changes.
4. Configure these gateway destinations, replacing the store host. Use publicly reachable IPv4, valid TLS and direct routes without redirects, caching or login challenges. Allow GET for notifications and returns, and POST for checkout validation. Redact full paths, query strings, signatures and request bodies in proxy, application and analytics logs. Treat checkout links as private.

| Gateway variable | Example |
| --- | --- |
| `EPAY_NOTIFY_URL` | `https://store.example.org/api/method/stapleport_collect.api.notify` |
| `EPAY_RETURN_URL` | `https://store.example.org/api/method/stapleport_collect.api.receipt` |
| `EPAY_CHECKOUT_URL` | `https://store.example.org/api/method/stapleport_collect.api.preflight` |

5. In Desk create a **Payment Gateway Account** for **Stapleport Collect**, choosing the company and a dedicated clearing account. Use Email and include `<a href="{{ payment_url }}">Pay invoice</a>` in the payment message. Configure an outgoing email account. Invoice, receivable account, Payment Request and clearing account must share one currency, USD or EUR. Use a separate account per currency.

## Upgrade and protect open requests

Back up the site, install the app update and run `bench --site store.example.org migrate` before reopening checkout. Version 1.1.3 adds a quote revision to the order. The previous migration added a per-order credential tag. Existing trades remain linked to their original merchant, gateway, network and site. New trades also bind to the key that created them.

Use [Collect EPay 0.1.2](https://github.com/ZWJKFLC/collect-downloads/releases/download/2026-12-23.2/stapleport-collect-epay-0.1.2.zip) or a compatible later gateway for automatic EUR repricing. Keep its original database. Forward the gateway's JSON error bodies unchanged, including HTTP 400. An older gateway can still handle current quotes, but a generic missing-order response cannot safely authorize a new exchange rate.

If the site has saved a quote without a trade ID, it first queries the gateway using the original order ID. A matching issued trade keeps the original price. If the quote is still current, the app can repeat the same submission under the same order ID. A quote older than four UTC calendar days can only be replaced after the gateway explicitly confirms it has no record of that order. The buyer sees the new rate, invoice total and payment amount before continuing. When verification fails, or an expired quote has an unresolved reservation, checkout stops. Check both records before asking the customer to try the original link again. Never delete a reservation to change the rate.

Upgrade the interactive gateway and set `EPAY_CHECKOUT_URL` as shown above. A signed POST lets the gateway recheck the request, invoice balance and payment method before offering payment. The endpoint returns plain text `payable` or `blocked` and cannot create a Payment Entry. A gateway without this feature can still process the original protocol, but an already opened gateway link can remain usable after cancellation. Test cancellation on the hosted page before going live. Previously copied addresses can still receive transfers.

Clear outstanding payments before changing merchant credentials. If an old BSC trade still needs reconciliation, keep its original gateway, database, notification route and key available. In the site's private configuration, add a top-level `stapleport_collect_previous` array with up to eight old profiles. Each profile must contain the original `origin`, `pid`, `network` (`bsc`) and an explicit `key`. Keep the same site origin. Use only trusted credentials. Never retain a compromised key.

These profiles are for notifications only. They cannot open checkout or authorize a new payment. The app verifies the signature and queries the matching original gateway before applying a payment. Keep the original ERPNext account and request intact until reconciliation finishes. Remove the retired profile once callbacks have cleared and restart workers after every configuration change. If the gateway or key has been lost, reconcile manually before issuing a replacement.

## Verify

From the app directory, run the offline protocol tests with Python 3.11 or later.

```sh
python3 -B -m unittest discover -s tests -v
```

For an optional loopback check, unpack the Collect EPay 0.1.2 ZIP and pass the path containing `gateway.js` to the test. Use Node.js 24 and Python 3.11 or later. A temporary gateway uses a local database and simulated payment responses. The test covers a missing order, a failed reservation, recovery with the same ID, a duplicate submission and a signed notification. No wallet or live credentials are required.

```sh
PYTHONPATH=. python3 -B tests/epay.py /path/to/Stapleport_EPay
```

From the Bench directory, exercise the installed ERPNext Payment Request and Payments controller classes with simulated records and gateway responses. This test creates no accounting records.

```sh
./env/bin/python apps/stapleport_collect/tests/framework.py -v
```

Then verify the site with a dedicated test customer.

1. On the test site submit a USD Sales Invoice. As an Accounts Manager, create and submit an inward Payment Request for the entire outstanding balance, choosing the configured gateway account. Leave email delivery enabled. Check that the request is **Initiated** on v15 or **Requested** on v16 and that its link starts with `https://store.example.org/api/method/stapleport_collect.api.checkout?token=`.
2. Open the link. Check the gateway host, sandbox network, asset and amount. A USD invoice maps one dollar to one payment unit. Repeat with EUR 0.99. Follow the first same-site redirect to finish checkout. The first checkout fetches the gateway's EUR/USD reference rate, rejects future quotes and quotes older than four UTC calendar days, multiplies in decimal and rounds up to the next cent. At 1.07 the checkout asks for 1.06 USDSP.
3. As System Manager inspect **Stapleport Collect Order**. Confirm the original total, quote date and rate for EUR, locked payment amount and trade ID. Reopening the link should reuse the same trade and quote. The hosted checkout handles wallet interaction. Check the chain and amount before signing. Test addresses and transactions are public.
4. A successful test transfer must leave the invoice outstanding, with no Payment Entry. Opening the receipt page cannot change that. A malformed notification must return `fail`. Open a second checkout without paying, cancel its Payment Request, then confirm that both the email link and the refreshed hosted page refuse payment. Check the gateway and chain for transfers before issuing any replacement.

## Live accounting and limits

Use an independent site, gateway, treasury, database and credentials for `bsc`. Review the deployment before accepting real funds. Keep the merchant identity and order history stable. Do not switch an active test site to live mode.

The app verifies the EPay V1 MD5 signature over the original fields and sends a signed HTTPS order query with both IDs. The query response relies on TLS. Merchant ID, order and trade IDs, title, asset, amount, settlement state and network must match. The payment request, customer invoice and clearing account are checked again under database locks. A verified duplicate notification acknowledges the same entry. The receipt page only displays instructions.

Use the submitted Payment Entry and cleared invoice for accounting. Reconcile wallet receipts, fees, exchange differences and treasury settlement separately. Merchant exposure includes exchange-rate changes and loss of parity. The USD price convention does not guarantee redemption. For expired links, failed callbacks or changed balances, compare both order records and chain confirmation before retrying or recording an adjustment. Do not request another transfer while a payment is unresolved.

This app excludes partial payment requests, subscriptions, POS, sales orders, outbound payments, refunds and automatic shipment. It does not store wallet keys or perform treasury settlement.

## Sandbox verification

We sent an adapter-generated €0.99 order to an isolated gateway and [paid 1.06 USDSP on Stapleport Testnet (78756)](https://blockscan-test.stapleport.com/tx/0x314c539208f0d7f52475fb0640a4b8c1e014e2a6cf6eedb6e8da03d6e3dc06a7) using the walletless checkout. A signed query returned `test_paid`, status 0 and no notification attempts. This check covers the adapter and checkout. No live transfer was made. Stock is controlled by the existing invoice and delivery workflow. Use a staging site for test invoices. Stop if your wallet shows a warning.

We installed all four apps on a fresh site. In a separate ERPNext 15 site with MariaDB we submitted a USD 100 Payment Request, reopened the checkout and verified that a status-zero notification left the balance untouched. With simulated live gateway responses, two concurrent notifications created one submitted Payment Entry, cleared the invoice and posted the expected debit.

For 1.1.0, we installed each version combination above on a fresh local MariaDB site. We submitted a USD 99 invoice and an inward request on each site with email delivery disabled. The gateway transport was simulated. A status-zero query and six incompatible request states each left the full invoice amount outstanding. Two matching notifications produced one submitted Payment Entry and a zero balance per site. These checks did not move funds.

## Support and policies

Need help with setup or a test payment? Use `/ask` in [Collect support on Discord](https://discord.gg/R2mCNM9GgT). Keep keys, checkout links and customer details private.

Contact [Stapleport](https://stapleport.com/contact/) or email agent@stapleport.com with your app versions and redacted reproduction steps. Omit credentials, customer details, checkout links, full URLs and signatures.

[Release notes](CHANGELOG.md) · [Privacy](PRIVACY.md) · [Terms](TERMS.md) · [MIT license](LICENSE)
