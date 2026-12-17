# Pull request

## What changed

One paragraph. Name the file and the symbol, not the intention.

## Blast radius

- [ ] Leaf: a userscript or a component no page includes yet
- [ ] A page on the sandbox only
- [ ] A theme or component the live branch renders (production change)

Production changes carry the sandbox URL and the rollback revision in this section.

## Proof

Paste the block `pwsh -File tools/verify_done.ps1 -Proof` prints. A claim that the gates
ran is not proof; the ledger with its tree digest is.

- Sandbox page:
- Screenshot or width checked (320 / 768 / desktop):

## Rollback

The revision number to restore, or the one line that undoes the change.

## Confidence

State a level and the risk you are least sure about. "High" with no named risk is not an
answer.
