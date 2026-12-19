app_name = "stapleport_collect"
app_title = "Stapleport Collect"
app_publisher = "Stapleport"
app_description = "Hosted checkout for ERPNext Sales Invoices"
app_email = "agent@stapleport.com"
app_license = "MIT"
required_apps = ["erpnext", "payments"]
after_install = "stapleport_collect.install.register"
