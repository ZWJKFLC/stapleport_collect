# Stapleport Collect privacy policy

## Information handled on the ERPNext site

The app reads the Payment Request, Sales Invoice and gateway account to check the customer, company, currency and outstanding amount. It stores an order with ERPNext record references, merchant ID, site and gateway origins, network, amounts, exchange rate, quote date and revision where applicable, gateway trade ID, checkout URL and the resulting Payment Entry reference. System Managers can inspect the order. ERPNext handles customer email delivery through the site's email provider.

## Information sent to the configured gateway

New orders store a per-order credential tag for verifying the original configuration. The site keeps active and optional retired credentials in private configuration. The hosted gateway can send a signed checkout check with merchant, order and trade identifiers, payment asset and amount. The app replies with payment availability.

To create a hosted checkout, the app sends the merchant ID, asset, payment amount, a random order identifier, the generic title “ERPNext invoice”, notification and return URLs, a fixed loopback value for the client IP field and a signature. Signed status queries include the merchant ID, random order identifier and gateway trade ID when available. For euro invoices it requests the gateway's EUR/USD rate. These requests omit customer names, email addresses, ERPNext invoice numbers and the shared secret.

Opening checkout connects the browser to the merchant's gateway. That operator can receive normal web request data such as the browser's IP address, the checkout URL and user agent. Payment links and callback URLs may appear in access logs. Restrict access to them and redact URLs and signatures. The app has no built-in analytics or reporting endpoint for Stapleport.

Wallet addresses, transaction amounts and transfer history on public networks can be visible indefinitely. The app does not request wallet private keys or recovery phrases.

## Retention and requests

The app has no automatic purge schedule. The merchant and its providers manage access, retention, backups and removal of site, email and gateway records. Removing a local record does not erase public chain history. Contact the merchant for access or correction requests concerning an invoice.

For software privacy questions, contact [Stapleport](https://stapleport.com/contact/) or agent@stapleport.com. Send only a redacted description of the issue.
