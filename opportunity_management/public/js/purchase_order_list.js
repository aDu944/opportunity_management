// Purchase Order — custom status as a NATIVE Frappe indicator.
//
// Loaded through doctype_list_js (hooks.py), NOT app_include_js: it then runs right
// after ERPNext's own purchase_order_list.js every time the doctype is loaded (list
// AND form), so it extends ERPNext's settings object instead of being overwritten by
// it. Read raw from disk - no build step, only clear-cache.
//
// Replaces purchase_order_list_extend.bundle.js (2026-08-17), which repainted any list
// cell whose text matched a status with inline hex colours from a body-wide
// MutationObserver: no dark mode, a dead filter on click, clipped labels, and the form
// pill rewritten on timers. Redesigned with Fable, 2026-11-25 (Ahmed).
//
// One function (get_indicator) is the single source of label + colour + filter:
//   - list column  -> formatter below (same markup Frappe itself emits)
//   - form header  -> frappe.get_indicator() calls it on every refresh, no code needed
//   - mobile list row, kanban cards, report view -> same
// No MutationObserver, no innerHTML rewriting, no timers, no hex colours.

(function () {
	const FIELD = "custom_delivery_payment_status";

	// stored value -> short list label, Frappe palette colour, hover text, expected docstatus
	const STATES = {
		"Received — Payment Due":   { label: "Payment Due",       colour: "red",    docstatus: 1, hint: "Received — Payment Due: goods fully received, supplier invoice not fully paid" },
		"Open":                     { label: "Open",              colour: "orange", docstatus: 1, hint: "Open: submitted, nothing received and nothing invoiced yet" },
		"In Progress":              { label: "In Progress",       colour: "yellow", docstatus: 1, hint: "In Progress: partly received and/or partly paid" },
		"On Hold":                  { label: "On Hold",           colour: "purple", docstatus: 1, hint: "On Hold: paused in ERPNext (Status > Hold)" },
		"Paid — Awaiting Delivery": { label: "Awaiting Delivery", colour: "blue",   docstatus: 1, hint: "Paid — Awaiting Delivery: invoices fully paid, nothing received yet" },
		"Shipped":                  { label: "Shipped",           colour: "cyan",   docstatus: 1, hint: "Shipped: a Shipping is In Transit, no Purchase Receipt yet" },
		"Completed":                { label: "Completed",         colour: "green",  docstatus: 1, hint: "Completed: fully received and fully paid" },
		"Closed":                   { label: "Closed",            colour: "gray",   docstatus: 1, hint: "Closed: closed manually in ERPNext" },
		"Draft":                    { label: "Draft",             colour: "gray",   docstatus: 0, hint: "Draft: not submitted yet" },
		"Cancelled":                { label: "Cancelled",         colour: "gray",   docstatus: 2, hint: "Cancelled" },
	};

	// Extend whatever is already there (ERPNext's object, other apps' additions).
	const settings = (frappe.listview_settings["Purchase Order"] =
		frappe.listview_settings["Purchase Order"] || {});
	const erpnext_get_indicator = settings.get_indicator;

	// The stored state, or null when it is blank/unknown or contradicts docstatus
	// (e.g. the form right after Submit still holds "Draft" until it reloads).
	function state_of(doc) {
		const state = STATES[doc[FIELD]];
		if (!state) return null;
		if (doc.docstatus != null && cint(doc.docstatus) !== state.docstatus) return null;
		return state;
	}

	settings.add_fields = (settings.add_fields || []).concat([FIELD]);

	// Let get_indicator decide Draft / Cancelled too (otherwise Frappe hard-codes them red).
	settings.has_indicator_for_draft = true;
	settings.has_indicator_for_cancelled = true;

	settings.get_indicator = function (doc) {
		const state = state_of(doc);
		if (state) return [__(state.label), state.colour, FIELD + ",=," + doc[FIELD]];
		// Fallbacks: legacy blank rows, stale value, or a doc fetched without the field.
		if (cint(doc.docstatus) === 0) return [__("Draft"), "gray", "docstatus,=,0"];
		if (cint(doc.docstatus) === 2) return [__("Cancelled"), "gray", "docstatus,=,2"];
		return erpnext_get_indicator && erpnext_get_indicator(doc);
	};

	// List column for the custom field: Frappe's own indicator-pill markup, so it
	// follows light/dark theme, truncates with an ellipsis, and the list's delegated
	// ".filterable" click handler applies data-filter. Adds the full meaning on hover.
	settings.formatters = Object.assign({}, settings.formatters);
	settings.formatters[FIELD] = function (value, df, doc) {
		const indicator = settings.get_indicator(doc);
		if (!indicator) return "";
		const state = state_of(doc);
		const esc = frappe.utils.escape_html;
		return `<span class="indicator-pill ${indicator[1]} filterable no-indicator-dot ellipsis"
			data-filter="${esc(indicator[2])}" title="${esc(state ? __(state.hint) : indicator[0])}">
			<span class="ellipsis">${esc(indicator[0])}</span>
		</span>`;
	};

	// No onload here, so ERPNext's Close / Reopen / bulk actions are untouched. A file
	// that needs one must wrap the previous onload, never assign over it - see
	// iraqi_customs' purchase_order_list.js.
})();
