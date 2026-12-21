# Contributing

- Read [PLAN.md](PLAN.md) first. The safety model in §9 is not optional: every
  change that writes to a target disk must go through a playbook with a backup,
  a verification step, and a rollback.
- The AI never produces shell commands. New repairs are added as playbooks, not
  as prompt changes.
- Knowledge base articles (`kb/`) must be original text. Don't paste vendor
  documentation.
- Run `make test-unit` (or `.\scripts\test.ps1 -Unit`) before sending a change.
  Changes to the image or boot menus also need `make test-vm`.
- Shell scripts must use LF line endings (enforced by `.gitattributes`).
- By contributing you agree to license your work under GPL-3.0-or-later
  (code) or CC-BY-SA-4.0 (knowledge base text).
