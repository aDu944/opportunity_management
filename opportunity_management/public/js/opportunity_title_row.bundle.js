// Section title rows on Opportunity - the same shape as on Quotation (item_code
// TITLE-ROW, custom_is_title_row, custom_title_text), so "Make Quotation" carries the
// headings across field for field and the Quotation Title Row hook zeros their prices.
// Added 2026-11-24 with the parse filing a document's section headings here (Ahmed).

frappe.ui.form.on("Opportunity", {
	refresh(frm) {
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Add Title Row"), () => {
				frappe.prompt(
					[{ label: __("Section Title"), fieldname: "title_text", fieldtype: "Data", reqd: 1 }],
					(values) => {
						const row = frm.add_child("items");
						row.item_code = "TITLE-ROW";
						row.custom_is_title_row = 1;
						row.custom_title_text = values.title_text;
						row.item_name = values.title_text;
						row.description = values.title_text;
						row.qty = 1;
						row.uom = "Nos";
						row.rate = 0;
						row.amount = 0;
						frm.refresh_field("items");
						frm.trigger("alk_style_title_rows");
					},
					__("Add Section Title"),
					__("Add")
				);
			});
		}
		setTimeout(() => frm.trigger("alk_style_title_rows"), 100);
	},

	alk_style_title_rows(frm) {
		if (!document.getElementById("alk-opp-title-row-styles")) {
			const style = document.createElement("style");
			style.id = "alk-opp-title-row-styles";
			style.textContent = `
				[data-fieldname="items"] .grid-row[data-is-title="1"] {
					background-color: #fff7d1 !important;
					font-weight: 600;
				}`;
			document.head.appendChild(style);
		}
		const grid = frm.fields_dict.items && frm.fields_dict.items.grid;
		if (!grid) return;
		grid.wrapper.find(".grid-row").each(function () {
			const name = $(this).attr("data-name");
			const doc = name && locals["Opportunity Item"] && locals["Opportunity Item"][name];
			$(this).attr("data-is-title", doc && doc.custom_is_title_row ? "1" : "0");
		});
	},
});

frappe.ui.form.on("Opportunity Item", {
	custom_is_title_row(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.custom_is_title_row) {
			frappe.model.set_value(cdt, cdn, "item_code", "TITLE-ROW");
			frappe.model.set_value(cdt, cdn, "qty", 1);
			frappe.model.set_value(cdt, cdn, "rate", 0);
			if (!row.custom_title_text && row.description) {
				frappe.model.set_value(cdt, cdn, "custom_title_text", row.description);
			}
		}
		frm.trigger("alk_style_title_rows");
	},

	custom_title_text(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.custom_is_title_row && row.custom_title_text) {
			frappe.model.set_value(cdt, cdn, "description", row.custom_title_text);
			frappe.model.set_value(cdt, cdn, "item_name", row.custom_title_text);
		}
	},

	rate(frm, cdt, cdn) {
		// A heading carries no price.
		const row = locals[cdt][cdn];
		if (row.custom_is_title_row && row.rate) {
			frappe.model.set_value(cdt, cdn, "rate", 0);
		}
	},
});
