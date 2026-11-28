# AI assistant: specialised skills

A skill is a Markdown file with a short header. Its text is added to the assistant's instructions when the
conversation is about its subject; the model can also load any skill from the catalogue with the `load_skill`
tool. Built-in skills live in `backend/printos/assistant/skills/`; your own go in the `skills` folder of the PRINT OS
data directory (a file with the same `name` replaces the built-in one).

## Built-in skills

| Name | Subject |
|---|---|
| `diagnostic` | failed prints, recurring defects, machine errors — evidence first, ranked hypotheses with a cheap test each |
| `resine` | MSLA/LCD printing: exposure, adhesion, supports, film, lift, safety |
| `fdm` | filament printing: first layer, extrusion, thermal and mechanical defects, calibration order |
| `tranchage` | OrcaSlicer: presets, check before slicing, reading results, error codes, optimisation |
| `materiaux` | choosing and comparing materials, properties, storage and drying, stock |
| `geometrie` | mesh analysis and repair, units and scale, orientation, hollowing |
| `vision` | reading photos of prints, plates, films |
| `finances` | cost price, quotes, margin, profitability — always through the cost tool |
| `simulation` | finite-element check: boundary conditions, material data, safety factor, limits |
| `entretien` | maintenance tasks and counters, link with recent failures |
| `planification` | queue, workshop plan, batches and deadlines |
| `postprocess` | resin wash / dry / cure timers (user durations only), FDM finishing |
| `machines` | live state, commands, connection checks per protocol, where calibration is done |
| `conception` | design for printing: clearances, threads, snap fits, ribs |

## File format

```markdown
---
name: my-skill
title: Title shown in the interface
description: one line telling the model when to use it
keywords: resin, résine, resina, first layer, décoll*
related: resine, diagnostic
---
# Body in Markdown (methods, tables, rules)
```

- `keywords`: comma separated. A phrase ("first layer") scores 3, a word 2, and a stem ending with `*` matches every
  word that starts with it (`décoll*` → décolle, décollent, décollement). Accents and case are ignored.
- `related`: skills that often go with this one; they get a small bonus when this one is clearly selected.

## Selection

Up to three skills per turn. The current message counts fully, the four previous user messages count less (the
closer, the more), and skills active on the previous turn (selected or loaded by the model) stay unless stronger ones
take their place. A photo favours `vision`, a 3D file `geometrie`. If the selected skills are very long, the weakest is
dropped and the model can still load it. The skills used for each answer are stored with the message.

Write tool names exactly as the assistant knows them (in backticks); the test suite checks that every
`identifier` in a built-in skill is a real tool, tool argument or documented setting.
