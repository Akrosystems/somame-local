---
name: csv-tidy
description: Tidy a messy CSV into a clean copy, and report every change.
declared_tools: [documents]
---

# CSV tidy

Use this skill when the person asks to clean up a CSV or spreadsheet
export in the folder.

1. Read the file and describe it first: columns, row count, and the
   problems you see (blank rows, repeated headers, mixed date formats,
   stray spaces, numbers stored as text, duplicate rows).
2. Write a cleaned copy next to the original, with "-clean" added to the
   name. Never overwrite the original.
3. In the copy: one header row, column names in plain words, dates as
   YYYY-MM-DD, numbers without currency signs or thousands separators,
   spaces trimmed, exact duplicate rows removed.
4. Do not guess a value that is missing or unreadable: leave it blank and
   list it.
5. Finish with a short report of every kind of change and how many rows
   each touched, so the person can check the work.
