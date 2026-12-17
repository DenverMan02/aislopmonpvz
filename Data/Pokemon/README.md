# Pokémon data

This folder contains the game's canonical Pokémon records. It is data-only: no battle logic,
unit behavior, deployment rules, or other gameplay systems belong here.

## Generate the database

From the repository root, run:

\`\`\`powershell
python Data/Pokemon/build_data.py
\`\`\`

The importer writes \`Data/Pokemon/pokemon.json\`. It uses only Python's standard library and
caches API responses in the operating system's temporary directory, so rerunning it does not
needlessly download everything again. Use \`--refresh\` to bypass the cache and fetch current
source data again.

The importer intentionally does not commit generated data automatically. Review the generated
JSON, then commit it with the normal project workflow.

## Record scope

- One record per National Pokédex species, plus battle-relevant forms.
- Current base stats, types, and abilities; historical stat/ability changes are not retained.
- Evolution links and the conditions exposed by the source.
- A deliberately shallow learnset: level-up moves and TM compatibility only.
- Move references are stable move slugs. Move power, accuracy, effects, PP, and other move
  definitions are not duplicated here.
- Learnsets use the newest version group in which that Pokémon has level-up or machine learn data.
  The selected version group is recorded on each Pokémon. Machine entries are retained only when
  the corresponding item is a TM; HMs and TRs are excluded.
- Cosmetic-only forms (including purely visual gender variants) are omitted. Forms with different
  types, base stats, or abilities are included.
- Sprite paths are linked to matching files already present in \`Assets/Pokemon/Normal\` and
  \`Assets/Pokemon/Shiny\`. Unmatched form sprites remain \`null\` rather than pointing to the
  wrong image.

## Structure

\`pokemon.json\` is an object keyed by the Pokémon's stable \`id\`. A normal species uses its
species slug (for example, \`bulbasaur\`). A battle-relevant alternate form uses a form-specific
slug (for example, \`charizard-mega-x\`) and points back to its base species through
\`species_id\`.

Each record is validated against \`schema.json\`. The data stays intentionally shallow: a learnset
stores only move IDs and (for level-up moves) the learned level.

## Source and attribution

Species, form, stat, type, ability, evolution, and learn-method data are sourced from
[PokéAPI](https://pokeapi.co/). PokéAPI is licensed under the BSD 3-Clause License; see
[Credits/PokeAPI.txt](../../Credits/PokeAPI.txt). Pokémon names and related intellectual property
remain the property of their respective rights holders.
