from payments.utils import create_payment_gateway


def register():
    create_payment_gateway("Stapleport Collect", settings="Stapleport Collect Settings")
