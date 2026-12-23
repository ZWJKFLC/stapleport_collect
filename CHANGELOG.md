# Release notes

## 1.1.3

- Check for an existing gateway trade before a retry. Preserve the amount and order ID after an interrupted submission.
- Refresh an expired EUR quote only when the gateway confirms there is no reservation. Let the customer review the new amount before continuing. Keep unresolved or conflicting records for reconciliation.
- Run the [site migration and gateway upgrade](README.md#upgrade-and-protect-open-requests) before resuming checkout. The optional loopback test exercises Collect EPay 0.1.2 without sending funds.

## 1.1.2

- Revalidate open hosted checkouts against the original trade, submitted invoice, current balance, payment method and request status. Update the gateway and set `EPAY_CHECKOUT_URL` to enable this check.
- Bind new trades to their original credentials and support notification-only BSC profiles for planned credential rotation. Run the site migration and review the [upgrade steps](README.md#upgrade-and-protect-open-requests).
- Test ERPNext 15 and 16 for payment changes, cancelled requests, testnet isolation, key rotation and duplicate notifications.

## 1.1.1

- Let Frappe finish each successful checkout and notification transaction at the end of the request. The initial checkout redirects once within the same site to persist the quote before contacting the gateway to create a trade.
- Recheck the invoice and request under lock on the second request. A gateway timeout leaves the original quote available for a retry.

## 1.1.0

- Support ERPNext 16 inward Payment Requests. During submission, the gateway can create a link for the matching draft. Checkout and settlement require a submitted request in the Requested state. ERPNext 15 continues to require Initiated.
- Allow a private site-specific gateway key in `stapleport_collect.key`. Dedicated installations can continue using `STAPLEPORT_EPAY_KEY` when the site key is absent. An explicitly blank key fails validation.
- Test both versions, including notifications for cancelled requests, changed balances, duplicate notifications and testnet activity.

Back up before upgrading and run the site migration. Keep existing merchant and gateway settings stable. Reconcile all open requests before moving a site between ERPNext major versions. A v15 Initiated request cannot be settled as a v16 Requested request without a separate review of the outstanding invoice and gateway trade.

## 1.0.0

Hosted checkout for full-balance USD and EUR Sales Invoices in ERPNext 15, with a testnet default and verified live accounting.
