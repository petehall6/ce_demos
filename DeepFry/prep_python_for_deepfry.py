#!/usr/bin/env python3
"""Prepare crispy scripts for deep_fry by generating JSON manifests and list files."""

import argparse
import ast
import json
import sys
from collections import OrderedDict
from pathlib import Path

IGNORED_PREFIXES = ("clone_check_main", "NGS_summary_bar_plot")
IGNORED_NAMES = {"all_indels_barplot.py","deep_fry.py"}


def evaluate_script_value(node):
    if isinstance(node, ast.Constant):
        return node.value

    if isinstance(node, ast.List):
        return [evaluate_script_value(item) for item in node.elts]

    if isinstance(node, ast.Tuple):
        return tuple(evaluate_script_value(item) for item in node.elts)

    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id == "str" and len(node.args) == 1:
            return str(evaluate_script_value(node.args[0]))

        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "upper"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "str"
            and len(node.args) == 1
        ):
            return str(evaluate_script_value(node.args[0])).upper()

    raise ValueError(f"Unsupported expression: {ast.dump(node, include_attributes=False)}")


def normalize_python_filenames(joined_dir):
    """Replace spaces with underscores for .py file names.

    If normalized destination exists, append 2, 3, ... until unique.
    Returns log lines describing collision-based renames.
    """
    collision_notes = []
    for script_path in sorted(joined_dir.glob("*.py")):
        if " " not in script_path.name:
            continue

        base_target = script_path.with_name(script_path.name.replace(" ", ""))
        final_target = base_target

        if final_target.exists() and final_target != script_path:
            suffix_num = 2
            while True:
                candidate = base_target.with_name(
                    f"{base_target.stem}_{suffix_num}{base_target.suffix}"
                )
                if not candidate.exists():
                    final_target = candidate
                    break
                suffix_num += 1

            collision_notes.append(
                f"{script_path.name}\tname-collision: {base_target.name} exists; renamed to {final_target.name}"
            )

        script_path.rename(final_target)

    return collision_notes
    



def write_list_file(joined_dir, pattern, output_name):
    matches = sorted(path.name for path in joined_dir.glob(pattern) if path.is_file())
    output_path = joined_dir / output_name
    with open(output_path, "w", encoding="utf-8") as handle:
        for name in matches:
            handle.write(name + "\n")


def load_values_from_script(script_path):
    source = script_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(script_path))

    values = {}
    wanted = {"the_Seq", "the_Seq_start", "the_Seq_end", "test_list"}

    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name != "main":
            continue

        for statement in node.body:
            if not isinstance(statement, ast.Assign):
                continue

            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in wanted:
                    values[target.id] = evaluate_script_value(statement.value)

    missing = sorted(wanted - values.keys())
    if missing:
        raise ValueError(f"missing fields ({', '.join(missing)})")

    test_list = list(values["test_list"])
    if len(test_list) < 2:
        raise ValueError("no test sequences found")

    return values, test_list


def generate_manifests(joined_dir, skip_log_path, pre_notes=None):
    print("Creating JSON manifests")

    with open(skip_log_path, "w", encoding="utf-8") as skip_log:
        for note in pre_notes or []:
            print(f"Renaming note: {note}")
            skip_log.write(note + "\n")
        
        for script_path in sorted(joined_dir.glob("*.py")):
            if script_path.name in IGNORED_NAMES:
                reason = "ignored helper script"
                print(f"Skipping manifest for {script_path.name}: {reason}")
                skip_log.write(f"{script_path.name}\t{reason}\n")
                continue

            if script_path.name.startswith(IGNORED_PREFIXES):
                reason = "ignored utility script prefix"
                print(f"Skipping manifest for {script_path.name}: {reason}")
                skip_log.write(f"{script_path.name}\t{reason}\n")
                continue

            try:
                values, test_list = load_values_from_script(script_path)
            except (IndentationError, SyntaxError, UnicodeDecodeError, ValueError) as error:
                print(f"Skipping manifest for {script_path.name}: {error}")
                skip_log.write(f"{script_path.name}\t{error}\n")
                continue

            manifest = OrderedDict(
                crispy_id=script_path.stem,
                the_seq=values["the_Seq"],
                seq_start=values["the_Seq_start"],
                seq_end=values["the_Seq_end"],
                test_list=test_list,
            )

            manifest_path = script_path.with_suffix(".json")
            with open(manifest_path, "w", encoding="utf-8") as manifest_handle:
                json.dump(manifest, manifest_handle, indent=2)
                manifest_handle.write("\n")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Prepare joined crispy scripts for deep_fry by generating JSON manifests."
    )
    parser.add_argument(
        "joined_dir",
        help="Directory containing generated crispy scripts",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    joined_dir = Path(args.joined_dir).expanduser().resolve()

    if not joined_dir.is_dir():
        print(f"Error: joined directory not found: {joined_dir}", file=sys.stderr)
        return 1

    print("Creating program list")
    try:
        skip_log_path = joined_dir / "skipped_manifest_files.log"
        collision_notes = normalize_python_filenames(joined_dir)
        generate_manifests(
            joined_dir, skip_log_path, pre_notes=collision_notes
        )
        write_list_file(joined_dir, "*.py", "program_list.log")
        write_list_file(joined_dir, "*.json", "manifest_list.log")
    except Exception as error:
        print(f"Error preparing manifests: {error}", file=sys.stderr)
        return 1

    print(f"Wrote skip log: {skip_log_path}")
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
