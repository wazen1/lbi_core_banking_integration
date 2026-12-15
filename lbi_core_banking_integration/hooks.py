app_name = "lbi_core_banking_integration"
app_title = "LBI Core Banking Integration"
app_publisher = "LBI"
app_description = "ERPNext to Temenos T24 integration (Phase 1 PoC)"
app_email = "admin@example.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "lbi_core_banking_integration",
# 		"logo": "/assets/lbi_core_banking_integration/logo.png",
# 		"title": "LBI Core Banking Integration",
# 		"route": "/lbi_core_banking_integration",
# 		"has_permission": "lbi_core_banking_integration.api.permission.has_app_permission",
# 	}
# ]

# The dock, the rail down the left of the desk, is a document rather than a hook. Author it in
# Manage Dock on a developer-mode site and press Export to App, and it is written to
# `lbi_core_banking_integration/dock/lbi_core_banking_integration/lbi_core_banking_integration.json` for git to carry. An app that ships none has no
# rail: its sidebar gets a switcher in the header instead.
#
# A companion app, one that extends a host app rather than standing on its own, says so with
# `mount_on` on that same record, and its entries are appended to the host's rail. Mounting keeps
# the companion off the apps screen, so it takes precedence over any add_to_apps_screen above.

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/lbi_core_banking_integration/css/lbi_core_banking_integration.css"
# app_include_js = "/assets/lbi_core_banking_integration/js/lbi_core_banking_integration.js"

# include js, css files in header of web template
# web_include_css = "/assets/lbi_core_banking_integration/css/lbi_core_banking_integration.css"
# web_include_js = "/assets/lbi_core_banking_integration/js/lbi_core_banking_integration.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "lbi_core_banking_integration/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_kanban_js = {"doctype" : "public/js/doctype_kanban.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "lbi_core_banking_integration/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "lbi_core_banking_integration.utils.jinja_methods",
# 	"filters": "lbi_core_banking_integration.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "lbi_core_banking_integration.install.before_install"
after_install = ["lbi_core_banking_integration.install.after_install", "lbi_core_banking_integration.bank_crm_setup.install"]
after_migrate = ["lbi_core_banking_integration.install.after_migrate", "lbi_core_banking_integration.bank_crm_setup.install"]
after_migrate.append("lbi_core_banking_integration.helpdesk_bridge.install")

# Uninstallation
# ------------

# before_uninstall = "lbi_core_banking_integration.uninstall.before_uninstall"
# after_uninstall = "lbi_core_banking_integration.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "lbi_core_banking_integration.utils.before_app_install"
# after_app_install = "lbi_core_banking_integration.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "lbi_core_banking_integration.utils.before_app_uninstall"
# after_app_uninstall = "lbi_core_banking_integration.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "lbi_core_banking_integration.build.after_build"

# To hook into the build process of other apps
# The list of apps being built is passed as an argument

# after_app_build = "lbi_core_banking_integration.build.after_app_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "lbi_core_banking_integration.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["lbi_core_banking_integration.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"lbi_core_banking_integration.tasks.all"
# 	],
# 	"daily": [
# 		"lbi_core_banking_integration.tasks.daily"
# 	],
# 	"hourly": [
# 		"lbi_core_banking_integration.tasks.hourly"
# 	],
# 	"weekly": [
# 		"lbi_core_banking_integration.tasks.weekly"
# 	],
# 	"monthly": [
# 		"lbi_core_banking_integration.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "lbi_core_banking_integration.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "lbi_core_banking_integration.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "lbi_core_banking_integration.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "lbi_core_banking_integration.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["lbi_core_banking_integration.utils.before_request"]
# after_request = ["lbi_core_banking_integration.utils.after_request"]

# Job Events
# ----------
# before_job = ["lbi_core_banking_integration.utils.before_job"]
# after_job = ["lbi_core_banking_integration.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"lbi_core_banking_integration.auth.validate"
# ]

# on_social_login = "lbi_core_banking_integration.auth.on_social_login"

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []


# Account form: T24 mapping section (no core file changes)
doctype_js = {"Account": "public/js/account_t24.js", "Asset": "public/js/asset_t24.js", "Asset Category": "public/js/asset_category_t24.js", "Journal Entry": "public/js/journal_entry_t24.js"}
app_include_js = [
	"/assets/lbi_core_banking_integration/js/bank_crm.js",
	"/assets/lbi_core_banking_integration/js/bank_crm_lists.js",
]

doc_events = {
	"Bank CRM Customer": {
		"validate": "lbi_core_banking_integration.bank_crm.validate_customer",
		"on_update": "lbi_core_banking_integration.helpdesk_bridge.sync_profile",
	},
	"Bank CRM Complaint": {"validate": "lbi_core_banking_integration.bank_crm.validate_complaint"},
	"HD Customer": {"validate": "lbi_core_banking_integration.helpdesk_bridge.validate_hd_customer"},
	"HD Ticket": {"validate": "lbi_core_banking_integration.helpdesk_bridge.validate_ticket"},
	"T24 Account Mapping": {
		"on_update": "lbi_core_banking_integration.financial_queue.on_mapping_changed",
		"on_trash": "lbi_core_banking_integration.financial_queue.on_mapping_changed",
	},
	"T24 Connection Settings": {"on_update": "lbi_core_banking_integration.financial_queue.on_connection_changed"},
	"T24 Posting Batch": {"on_update": "lbi_core_banking_integration.financial_queue.on_batch_changed"},
	"Journal Entry": {
		"on_submit": [
			"lbi_core_banking_integration.accounting_engine.on_journal_entry_submit",
			"lbi_core_banking_integration.asset_integration.on_journal_entry_submit",
		],
		"on_cancel": [
			"lbi_core_banking_integration.accounting_engine.on_journal_entry_cancel",
			"lbi_core_banking_integration.asset_integration.on_journal_entry_cancel",
		],
	}
}
