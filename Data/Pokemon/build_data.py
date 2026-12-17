#!/usr/bin/env python3
"""Build the Pokémon database from the current PokéAPI v2 records.

Run from any working directory:
    python Data/Pokemon/build_data.py
    python Data/Pokemon/build_data.py --refresh
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API = "https://pokeapi.co/api/v2/"
ROOT = Path(__file__).resolve().parents[2]
OUTPUT = Path(__file__).resolve().with_name("pokemon.json")
CACHE = Path(tempfile.gettempdir()) / "pokemon-vs-the-universe-pokeapi-cache"
MAX_WORKERS = 8
TIMEOUT_SECONDS = 40
GENERATION_NUMBERS = {
    "generation-i": 1,
    "generation-ii": 2,
    "generation-iii": 3,
    "generation-iv": 4,
    "generation-v": 5,
    "generation-vi": 6,
    "generation-vii": 7,
    "generation-viii": 8,
    "generation-ix": 9,
    "generation-x": 10,
}
REF_FIELDS = {
    "item", "held_item", "known_move", "known_move_type", "location",
    "party_species", "party_type", "trade_species",
}
VALUE_FIELDS = {
    "min_level", "min_happiness", "min_beauty", "min_affection", "gender",
    "relative_physical_stats", "time_of_day", "needs_overworld_rain",
    "turn_upside_down",
}


def fetch_json(url: str, refresh: bool) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".json")

    if cache_file.exists() and not refresh:
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cache_file.unlink(missing_ok=True)

    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "PokemonVsTheUniverseDataBuilder/1.0",
        },
    )

    for attempt in range(5):
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                data = json.loads(response.read().decode("utf-8"))
            temp_file = cache_file.with_suffix(".tmp")
            temp_file.write_text(json.dumps(data), encoding="utf-8")
            temp_file.replace(cache_file)
            return data
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 4:
                raise RuntimeError(f"PokéAPI returned HTTP {exc.code} for {url}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt == 4:
                raise RuntimeError(f"Could not fetch {url}: {exc}") from exc
        time.sleep(min(2 ** attempt, 16))

    raise RuntimeError(f"Could not fetch {url}")


def fetch_many(resources: list[dict], label: str, refresh: bool) -> dict[str, dict]:
    unique = {item["url"] for item in resources}
    urls = sorted(unique)
    results: dict[str, dict] = {}

    if not urls:
        return results

    print(f"{label}: {len(urls):,} records")
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        jobs = {executor.submit(fetch_json, url, refresh): url for url in urls}
        for count, future in enumerate(as_completed(jobs), start=1):
            url = jobs[future]
            results[url] = future.result()
            if count % 100 == 0 or count == len(urls):
                print(f"  fetched {count:,}/{len(urls):,}")

    return results


def generation_number(name: str) -> int:
    return GENERATION_NUMBERS.get(name, 0)


def get_english_name(species: dict) -> str:
    for entry in species.get("names", []):
        if entry.get("language", {}).get("name") == "en":
            return entry["name"]
    return species["name"].replace("-", " ").title()


def get_national_dex(species: dict) -> int | None:
    for entry in species.get("pokedex_numbers", []):
        if entry.get("pokedex", {}).get("name") == "national":
            return entry.get("entry_number")
    return None


def stat_block(pokemon: dict) -> dict:
    aliases = {
        "hp": "hp",
        "attack": "attack",
        "defense": "defense",
        "special-attack": "special_attack",
        "special-defense": "special_defense",
        "speed": "speed",
    }
    values = {
        aliases[item["stat"]["name"]]: item["base_stat"]
        for item in pokemon.get("stats", [])
        if item["stat"]["name"] in aliases
    }
    return values


def type_list(pokemon: dict) -> list[str]:
    return [
        item["type"]["name"]
        for item in sorted(pokemon.get("types", []), key=lambda value: value["slot"])
    ]


def ability_block(pokemon: dict) -> dict:
    normal = []
    hidden = None
    for item in sorted(pokemon.get("abilities", []), key=lambda value: value["slot"]):
        name = item["ability"]["name"]
        if item["is_hidden"]:
            hidden = name
        else:
            normal.append(name)
    return {"normal": normal, "hidden": hidden}


def battle_signature(pokemon: dict) -> tuple:
    abilities = ability_block(pokemon)
    return (
        tuple(type_list(pokemon)),
        tuple(sorted(stat_block(pokemon).items())),
        tuple(abilities["normal"]),
        abilities["hidden"],
    )


def evolution_condition(detail: dict) -> dict:
    result = {}
    trigger = detail.get("trigger")
    if trigger:
        result["trigger"] = trigger.get("name")

    for key in REF_FIELDS:
        value = detail.get(key)
        if isinstance(value, dict) and value.get("name"):
            result[key] = value["name"]

    for key in VALUE_FIELDS:
        value = detail.get(key)
        if value is not None:
            result[key] = value

    return result


def collect_evolutions(chain: dict) -> dict[str, list[dict]]:
    transitions: dict[str, list[dict]] = {}

    def visit(node: dict) -> None:
        source = node["species"]["name"]
        for child in node.get("evolves_to", []):
            target = child["species"]["name"]
            conditions = [
                evolution_condition(item)
                for item in child.get("evolution_details", [])
            ]
            transitions.setdefault(source, []).append({
                "to": target,
                "conditions": conditions,
            })
            visit(child)

    visit(chain["chain"])
    return transitions


def choose_learnset(pokemon: dict, version_order: dict[str, int]) -> tuple:
    groups: dict[str, int] = {}
    for move in pokemon.get("moves", []):
        for detail in move.get("version_group_details", []):
            method = detail["move_learn_method"]["name"]
            if method in ("level-up", "machine"):
                group = detail["version_group"]["name"]
                groups[group] = version_order.get(group, 0)

    if not groups:
        return None, [], []

    selected = max(groups, key=lambda group: (groups[group], group))
    level_map: dict[str, int] = {}
    machine_moves: dict[str, str] = {}

    for move in pokemon.get("moves", []):
        move_id = move["move"]["name"]
        for detail in move.get("version_group_details", []):
            if detail["version_group"]["name"] != selected:
                continue
            method = detail["move_learn_method"]["name"]
            if method == "level-up":
                level = detail.get("level_learned_at", 0)
                level_map[move_id] = min(level, level_map.get(move_id, level))
            elif method == "machine":
                machine_moves[move_id] = move["move"]["url"]

    level_up = [
        {"level": level, "move": move}
        for move, level in sorted(level_map.items(), key=lambda item: (item[1], item[0]))
    ]
    return selected, level_up, sorted(machine_moves.items())


def is_tm_item(item_name: str) -> bool:
    return item_name.startswith("tm")


def build_sprite_index(folder: Path) -> dict[str, str]:
    index = {}
    if not folder.exists():
        return index
    for path in folder.glob("*.png"):
        index[path.stem.lower()] = path.name
        index[re.sub(r"[^a-z0-9]", "", path.stem.lower())] = path.name
    return index


def find_sprite(slug: str, index: dict[str, str], folder_name: str) -> str | None:
    normalized = re.sub(r"[^a-z0-9]", "", slug.lower())
    filename = index.get(slug.lower()) or index.get(normalized)
    if not filename:
        return None
    return f"res://Assets/Pokemon/{folder_name}/{filename}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Pokémon data from PokéAPI.")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore cached API responses and fetch current records again.",
    )
    args = parser.parse_args()

    print("Fetching PokéAPI indexes...")
    pokemon_index = fetch_json(API + "pokemon?limit=10000", args.refresh)
    version_index = fetch_json(API + "version-group?limit=1000", args.refresh)

    version_resources = version_index.get("results", [])
    version_details = fetch_many(version_resources, "Version groups", args.refresh)
    version_order = {
        item["name"]: version_details[item["url"]].get("order") or 0
        for item in version_resources
    }

    pokemon_resources = pokemon_index.get("results", [])
    pokemon_details = fetch_many(pokemon_resources, "Pokémon/forms", args.refresh)

    species_resources_by_url = {}
    for detail in pokemon_details.values():
        species_ref = detail.get("species")
        if species_ref:
            species_resources_by_url[species_ref["url"]] = species_ref

    species_details = fetch_many(
        list(species_resources_by_url.values()), "Species", args.refresh
    )

    chain_resources_by_url = {}
    for species in species_details.values():
        chain = species.get("evolution_chain")
        if chain:
            chain_resources_by_url[chain["url"]] = chain

    chain_details = fetch_many(
        list(chain_resources_by_url.values()), "Evolution chains", args.refresh
    )
    evolutions_by_species = {}
    for chain in chain_details.values():
        evolutions_by_species.update(collect_evolutions(chain))

    default_by_species = {}
    for detail in pokemon_details.values():
        if detail.get("is_default"):
            default_by_species[detail["species"]["name"]] = detail

    # Select a learnset version for every Pokémon/form and collect machine candidates.
    learnset_selection = {}
    machine_move_resources = {}
    for detail in pokemon_details.values():
        group, level_up, machine_moves = choose_learnset(detail, version_order)
        learnset_selection[detail["name"]] = (group, level_up, machine_moves)
        for move_id, url in machine_moves:
            machine_move_resources[url] = {"url": url}

    move_details = fetch_many(
        list(machine_move_resources.values()), "Machine moves", args.refresh
    )

    normal_sprites = build_sprite_index(ROOT / "Assets" / "Pokemon" / "Normal")
    shiny_sprites = build_sprite_index(ROOT / "Assets" / "Pokemon" / "Shiny")

    records = {}
    skipped_cosmetic = 0

    for detail in pokemon_details.values():
        species_ref = detail.get("species")
        species = species_details.get(species_ref["url"]) if species_ref else None
        if not species:
            continue

        species_id = species["name"]
        is_default = bool(detail.get("is_default"))
        default_detail = default_by_species.get(species_id)

        if not is_default and default_detail:
            if battle_signature(detail) == battle_signature(default_detail):
                skipped_cosmetic += 1
                continue

        dex_number = get_national_dex(species)
        if dex_number is None:
            continue

        pokemon_id = species_id if is_default else detail["name"]
        form_id = None
        if not is_default:
            prefix = species_id + "-"
            form_id = detail["name"][len(prefix):] if detail["name"].startswith(prefix) else detail["name"]

        species_name = get_english_name(species)
        display_name = species_name
        if form_id:
            display_name += " (" + form_id.replace("-", " ").title() + ")"

        group, level_up, machine_moves = learnset_selection.get(
            detail["name"], (None, [], [])
        )

        tms = []
        for move_id, move_url in machine_moves:
            move_detail = move_details.get(move_url, {})
            if any(
                machine.get("version_group", {}).get("name") == group
                and is_tm_item(machine.get("machine", {}).get("item", {}).get("name", ""))
                for machine in move_detail.get("machines", [])
            ):
                tms.append(move_id)

        evolves_from_ref = species.get("evolves_from_species")
        record = {
            "id": pokemon_id,
            "species_id": species_id,
            "national_dex": dex_number,
            "name": species_name,
            "display_name": display_name,
            "generation": generation_number(species.get("generation", {}).get("name", "")),
            "is_default": is_default,
            "form_id": form_id,
            "types": type_list(detail),
            "base_stats": stat_block(detail),
            "abilities": ability_block(detail),
            "evolves_from": evolves_from_ref["name"] if evolves_from_ref else None,
            "evolutions": evolutions_by_species.get(species_id, []) if is_default else [],
            "learnset": {
                "source_version_group": group,
                "level_up": level_up,
                "tms": sorted(set(tms)),
            },
            "sprites": {
                "normal": find_sprite(pokemon_id, normal_sprites, "Normal"),
                "shiny": find_sprite(pokemon_id, shiny_sprites, "Shiny"),
            },
        }
        records[pokemon_id] = record

    ordered_records = dict(
        sorted(records.items(), key=lambda item: (item[1]["national_dex"], item[0]))
    )
    output = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {
            "name": "PokéAPI",
            "api": API,
            "learnset_policy": (
                "Newest version group with level-up or machine learn data for each "
                "Pokémon; keep level-up moves and TM items only."
            ),
        },
        "pokemon": ordered_records,
    }

    temp_output = OUTPUT.with_suffix(".tmp")
    temp_output.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp_output.replace(OUTPUT)

    print()
    print(f"Generated {len(ordered_records):,} Pokémon/form records.")
    print(f"Skipped {skipped_cosmetic:,} cosmetic-only forms.")
    print(f"Output: {OUTPUT}")
    print("Review the file, then commit it with the project.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, HTTPError, URLError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
