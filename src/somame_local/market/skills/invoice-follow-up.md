---
name: invoice-follow-up
description: Draft polite reminders for overdue invoices, from the list in the folder.
declared_tools: [documents]
---

# Invoice follow-up

Use this skill when the person asks to chase unpaid invoices.

1. Find the list of open invoices in the folder (a spreadsheet or CSV with
   the customer, invoice number, amount, currency and due date). If there
   is none, ask for it; do not invent invoices.
2. Work out how many days each one is overdue from today's date. Leave out
   anything not yet due.
3. Draft one reminder per customer, covering all of that customer's
   overdue invoices, in the tone that matches how late it is:
   - up to 14 days: a friendly note that the invoice may have been missed;
   - 15 to 45 days: a firmer note asking for a payment date;
   - over 45 days: a formal note that names the amount and asks the
     customer to call.
4. Quote the invoice numbers, amounts and due dates exactly as the list has
   them. Never add interest, fees or threats the person did not ask for.
5. Save the drafts as one text file per customer in a `reminders` folder,
   and finish with a table of who is owed what and how late.

Never send anything. The person reads the drafts and sends them.
