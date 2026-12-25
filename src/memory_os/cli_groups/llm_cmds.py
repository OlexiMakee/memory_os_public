import argparse
import json
import sys
from pathlib import Path

from memory_os import MemoryOSConfig
from memory_os.cli_groups.util_cmds import json_message



def cmd_idea(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.prompt_registry import PromptRegistry, idea_expand_dry_run

    registry = PromptRegistry(config)
    rendered = idea_expand_dry_run(registry, args.text)
    if args.format == "json":
        print(json.dumps({"text": args.text, "rendered_prompt": rendered}, indent=2))
    else:
        print(rendered)
        print("\n(rendered only — no LLM call was made; pass this prompt to a provider yourself)")
    return 0


@json_message
def cmd_eval(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.eval_runner import EvalRunner

    runner = EvalRunner(config)
    action = args.eval_action

    if action == "list":
        suites = runner.list_suites()
        if args.format == "json":
            print(json.dumps(suites, indent=2))
        else:
            for s in suites:
                print(f"{s['name']}\t{s['kind']}\tcases={s['case_count']}\tthreshold={s['pass_threshold']}\t{s['description']}")
        return 0

    if action == "run":
        result = runner.run(args.suite)
        if args.format == "json":
            print(json.dumps(result, indent=2))
        else:
            metric_part = ""
            if "metric" in result:
                metric_part = f", recall@5={result['recall_at_5']:.2f}, precision@5={result['precision_at_5']:.2f}, mrr={result['mrr']:.2f}"
            print(f"{result['suite']} [{result['kind']}]: {result['status']} (pass_rate={result['pass_rate']:.2f}{metric_part}, threshold={result['pass_threshold']})")
            for name, rate in result.get("categories", {}).items():
                print(f"  {name}: {rate:.2f}")
            for c in result.get("cases", []):
                print(f"  [{'PASS' if c.get('passed') else 'FAIL'}] {c['id']}: {c.get('detail', '')}")
            if result.get("error"):
                print(f"  error: {result['error']}")
        return 0 if result["ok"] else 1

    if action == "export":
        from memory_os.toolkit.eval_export import write_export

        try:
            path = write_export(args.suite, args.target)
        except (FileNotFoundError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(f"Wrote {path}")
        return 0

    # compare
    try:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        candidate = json.loads(Path(args.candidate).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    diff = runner.compare(baseline, candidate)
    if args.format == "json":
        print(json.dumps(diff, indent=2))
    else:
        print(f"pass_rate delta: {diff['pass_rate_delta']:+.2f}")
        for f in diff["flipped_cases"]:
            print(f"  {f['id']}: {f['baseline_passed']} -> {f['candidate_passed']}")
    return 0

def cmd_route(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.routing_policy import RoutingPolicy

    decision = RoutingPolicy(config).route(args.task)
    if args.format == "json":
        print(json.dumps(decision, indent=2))
    else:
        print(f"{decision['task_type']} -> {decision['provider']}/{decision['model']} ({decision['reason']})")
    return 0

def cmd_budget(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.routing_policy import RoutingPolicy

    status = RoutingPolicy(config).budget_status()
    if args.format == "json":
        print(json.dumps(status, indent=2))
    else:
        print(f"Tokens used: {status['tokens_used']}/{status['daily_budget']} (remaining: {status['remaining']})")
        if status["exhausted"]:
            print("  [!] daily budget exhausted")
    return 0

def cmd_adapters_audit(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.adapters import (
        ollama_adapter, litellm_adapter, otel_exporter,
        pydantic_ai_bridge, mcp_adapter,
    )

    report = {
        "ollama": ollama_adapter.OllamaAdapter().audit(),
        "litellm": litellm_adapter.LiteLLMAdapter().audit(),
        "otel": otel_exporter.OtelExporter(config).audit(),
        "pydantic_ai": pydantic_ai_bridge.audit(),
        "mcp": mcp_adapter.audit(),
    }
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        for name, status in report.items():
            print(f"{name}\tavailable={status['available']}")
    return 0

def cmd_mcp(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.adapters import mcp_adapter

    if args.mcp_action == "manifest":
        result = mcp_adapter.manifest()
    elif args.mcp_action == "audit":
        result = mcp_adapter.audit()
    else:  # serve
        result = mcp_adapter.serve(config, dry_run=not args.write)
    # A real server owns stdout: anything there that is not a protocol message breaks the client.
    serving = args.mcp_action == "serve" and args.write
    print(json.dumps(result, indent=2), file=sys.stderr if serving else sys.stdout)
    return 0 if result.get("ok", True) else 1

def cmd_run(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.run_records import RunRecordStore

    store = RunRecordStore(config)
    action = args.run_action
    try:
        if action == "start":
            inputs = json.loads(args.inputs) if args.inputs else {}
            record = store.start(args.workflow, inputs=inputs)
        elif action == "status":
            record = store.status(args.run_id)
        elif action == "resume":
            record = store.resume(args.run_id)
        elif action == "complete":
            outputs = json.loads(args.outputs) if args.outputs else {}
            record = store.complete(args.run_id, outputs=outputs)
        elif action == "list":
            runs = store.list_runs()
            if args.format == "json":
                print(json.dumps(runs, indent=2))
            else:
                for r in runs:
                    print(f"{r['run_id']}\t{r['workflow_name']}\t{r['status']}\tstep={r['current_step']}")
            return 0
        else:  # abort
            record = store.abort(args.run_id)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(record, indent=2))
    else:
        print(f"{record['run_id']}\t{record['workflow_name']}\t{record['status']}\tstep={record['current_step']}")
    return 0

def cmd_provider(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.routing_policy import RoutingPolicy

    policy = RoutingPolicy(config)
    if args.provider_action == "list":
        providers = policy.list_providers()
        if args.format == "json":
            print(json.dumps(providers, indent=2))
        else:
            for p in providers:
                print(f"{p['name']}\tinstalled={p['adapter_installed']}\tconfigured={p['configured']}")
        return 0

    # test
    result = policy.test_provider(args.name)
    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['name']}: {'OK' if result['ok'] else 'NOT READY'} ({result['detail']})")
    return 0 if result["ok"] else 1

def cmd_prompt(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.prompt_registry import PromptRegistry

    registry = PromptRegistry(config)
    action = args.prompt_action

    if action == "list":
        prompts = registry.list_prompts()
        if args.format == "json":
            print(json.dumps(prompts, indent=2))
        else:
            for p in prompts:
                print(f"{p['id']}\tv{p['version']}\t{p['sha256']}\t{p['purpose']}")
        return 0

    if action == "show":
        try:
            data = registry.show(args.id)
        except FileNotFoundError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if args.format == "json":
            print(json.dumps(data, indent=2))
        else:
            print(f"# {data.get('id')} (v{data.get('version')}, {data.get('sha256')})")
            print(f"Purpose: {data.get('purpose')}")
            print(f"Inputs: {data.get('inputs')}  Outputs: {data.get('outputs')}")
            print(f"Forbidden: {data.get('forbidden')}")
            print()
            print(data.get("body", ""))
        return 0

    if action == "render":
        inputs = {}
        for pair in args.input or []:
            if "=" not in pair:
                print(f"Error: --input expects key=value, got {pair!r}", file=sys.stderr)
                return 1
            key, value = pair.split("=", 1)
            inputs[key] = value
        try:
            rendered = registry.render(args.id, inputs)
        except FileNotFoundError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(rendered)
        return 0

    # verify
    result = registry.verify()
    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(f"Prompt verify: {'OK' if result['ok'] else 'FAILED'}")
        for err in result["errors"]:
            print(f"  [!] {err}")
    return 0 if result["ok"] else 1

def cmd_compile_prompt(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.prompt_compiler import compile_context
    root = Path(args.root).resolve()
    print(compile_context(root))
    return 0
