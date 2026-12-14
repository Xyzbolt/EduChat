
# Outline
---
1. Formatting
2. Git
3. Regulations

# Formatting
---

1. No placeholders or dead code
Do not leave TODO comments, commented-out code, or placeholder implementations in the final output. Open work belongs in `todo.md`. Docstrings, invariants, and short comments that explain non-obvious protocol or safety rules are allowed.
2. Variable names
Choose concise but understandable names. `variable.md` documents wire fields, models, structs, configuration constants, and other values that must stay consistent across languages. It does not need an entry for every local variable.
3. Files
`files.md` is the canonical registry for every added file and the reason it exists. Follow the tree in `Structure.md` as a guide; when a new file is required, append it to `files.md` with a one-line reason and update the tree.
4. Wire compatibility
Fields shared across Python, Dart, Kotlin, and C++ use the exact names in `packets.md`. Do not introduce aliases such as `message-type` for `message_type`, and do not change units or integer widths without a spec update.


# Git
---

1. Always resolve git before working
Make sure to run git init, git fetch or git pull as needed before working. If you cannot run it, ask the user.
2. Commit, but don't push
Commit your changes modularly and regularly. Commits should not be too small or large and should contribute majorly to logic. Commit your changes but DO NOT PUSH TO REMOTE. Commit messages should be concise but complete.
3. Use branches for large changes and separate parts of the codebase
Always use git merge for the branches, and make sure to resolve all branches by the end of a prompt.


# Regulations
---

1. Markdowns
Use the markdowns where given for structure, logic, and style. If changes are needed, add them to the end of the markdown with an explanation and code point (file name and line number).
2. Structure, logic and style
If you change the given logic, always add it to the end of the .md. It may or may not be approved on the next run. New canonical design documents are named normally and registered in `files.md`; use `*_ai.md` only for unapproved proposals or appendices.
3. Todo.md
Keep a todo list and work with it. Add the commit code that completed a list item.
4. ESP32 flash
The tracker application performs no runtime flash writes for protocol state. Registry, map, challenges, and rate-limit state are RAM-only. A design that needs persistence across a tracker reboot must use the tracker reset and re-registration flow, not flash.
5. Security review
Any packet, crypto, or authentication change must be checked against `packets.md`, `tracker.md`, and `client.md` in the same change. Do not leave one document describing the old behavior.
