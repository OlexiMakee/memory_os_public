import argparse
import json
import sys

from memory_os import MemoryOSConfig


def cmd_standards(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    if args.standards_action in {"list", "show"}:
        return _print_sections(args)

    from memory_os.toolkit.standards_installer import StandardsInstaller

    installer = StandardsInstaller(config)
    if args.standards_action == "install":
        ok, actions = installer.install(force=args.force, dry_run=args.dry_run)
        print("\n".join(actions), file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1

    report = installer.status()
    ok = all(item.ok for item in report)
    if args.format == "json":
        print(json.dumps({
            "ok": ok,
            "packaged_version": installer.standards.version,
            "components": [item.to_dict() for item in report],
        }, indent=2))
    else:
        print("\n".join(f"{item.state:<10} {item.component}" for item in report))
    if not ok:
        print("standards drift: run 'memory_os standards install'", file=sys.stderr)
    return 0 if ok else 1


def _print_sections(args: argparse.Namespace) -> int:
    from memory_os.standards import load_standards

    standards = load_standards()
    wanted = set(getattr(args, "section", None) or [])
    unknown = wanted - {s.number for s in standards.sections}
    if unknown:
        print(f"Error: unknown section(s): {', '.join(map(str, sorted(unknown)))}", file=sys.stderr)
        return 1
    sections = [s for s in standards.sections if not wanted or s.number in wanted]
    if args.format == "json":
        print(json.dumps({"version": standards.version, "sections": [s.to_dict() for s in sections]},
                         ensure_ascii=False, indent=2))
    elif args.standards_action == "list":
        print("\n".join(f"{s.number:>2}  {s.title} ({len(s.items)})" for s in sections))
    else:
        print("\n\n".join(
            "\n".join([f"## {s.number}. {s.title}", *(f"{s.number}.{i} {text}" for i, text in enumerate(s.items, 1))])
            for s in sections
        ))
    return 0
