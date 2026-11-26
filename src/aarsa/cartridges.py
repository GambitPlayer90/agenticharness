"""Lazy cartridge registry with compatibility exports."""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from fractions import Fraction
from importlib import import_module
from importlib.metadata import entry_points

from .domain import Cartridge, DomainTool, validate_cartridge


async def rational(runner, args):
    left = str(args["left"]); right = str(args["right"]); op = args["op"]
    if len(left) > 1000 or len(right) > 1000:
        raise ValueError("rational input too long")
    import re
    if not all(re.fullmatch(r"[+-]?(?:[0-9]+(?:/[0-9]+|\.[0-9]+)?|\.[0-9]+)", value) for value in (left, right)):
        raise ValueError("use bounded integers, fractions or decimal strings (no exponents)")
    a, b = Fraction(left), Fraction(right)
    if op == "add": value = a + b
    elif op == "sub": value = a - b
    elif op == "mul": value = a * b
    elif op == "div": value = a / b
    elif op == "compare": value = (a > b) - (a < b)
    else: raise ValueError("op must be add/sub/mul/div/compare")
    return {"left": left, "right": right, "op": op, "result": str(value)}


_STATIC = {
    "general": Cartridge("general", "Explore alternative explanations, use tools only as needed, track assumptions and unresolved questions.", "Distinguish observed facts from interpretations; seek discriminating evidence."),
    "coding": Cartridge("coding", "Inspect existing conventions and tests before editing. Make minimal coherent changes in your isolated checkout. Validate behavior, not just syntax.", "Look for regressions, missing tests, boundary cases and build failures. Verify the selected patch against a pristine checkout."),
    "math": Cartridge("math", "Explore alternative derivations, check boundary cases, and use exact calculations where practical. State assumptions and proof gaps.", "Seek counterexamples and check each nontrivial inference; numerical checks are not a proof.", (DomainTool("rational", "Exact arithmetic: rational(left,right,op).", rational),)),
    "research": Cartridge("research", "Separate source evidence, inference and uncertainty. Use supplied workspace documents and cite exact references.", "Check source provenance, contradictions, omissions and overclaiming. No unsourced certainty."),
}
_LOADERS = {"security": ("aarsa.security.cartridge", "create_cartridge")}
_ALIASES = {"solidity": "security", "smart_contract_security": "security"}
_CACHE: dict[str, Cartridge] = dict(_STATIC)


def _builtin(name: str) -> Cartridge:
    canonical = _ALIASES.get(name, name)
    if canonical in _CACHE:
        return _CACHE[canonical]
    if canonical in _LOADERS:
        module_name, function_name = _LOADERS[canonical]
        value = validate_cartridge(getattr(import_module(module_name), function_name)())
        _CACHE[canonical] = value
        return value
    raise KeyError(name)


class _BuiltinRegistry(Mapping[str, Cartridge]):
    def __getitem__(self, key: str) -> Cartridge:
        return _builtin(key)
    def __iter__(self) -> Iterator[str]:
        return iter((*_STATIC, *_LOADERS))
    def __len__(self) -> int:
        return len(_STATIC) + len(_LOADERS)


BUILTINS: Mapping[str, Cartridge] = _BuiltinRegistry()


def load_cartridge(name: str) -> Cartridge:
    canonical = _ALIASES.get(name, name)
    try:
        return _builtin(canonical)
    except KeyError:
        pass
    for ep in entry_points(group="aarsa.cartridges"):
        if ep.name == canonical:
            return validate_cartridge(ep.load()())
    raise ValueError(f"unknown cartridge {name}")


def canonical_name(name: str) -> str:
    return _ALIASES.get(name, name)


def shared_tools(cfg):
    from .managed_runtime import runtime_tool
    from .mcp_client import mcp_tool
    runtime = DomainTool("runtime_job", "Checkout-owned commands and PTYs with durable job records.", runtime_tool, False)
    mcp = DomainTool("mcp", "Explicit user-configured local MCP servers and named tools.", mcp_tool, False)
    return ((runtime,) if cfg.execution != "disabled" else ()) + ((mcp,) if cfg.execution == "trusted" and cfg.mcp_servers else ())


def tool_enabled(tool, cfg):
    if tool.name in ("runtime_job", "mcp"):
        return any(item.name == tool.name for item in shared_tools(cfg))
    execution_tools = {"experiment", "predicate_relation", "security_scale"}
    if tool.name in execution_tools and cfg.execution == "disabled":
        return False
    if tool.name == "predicate_relation" and not ({"z3", "bash"} & set(cfg.allowed_commands)):
        return False
    return True


DomainModule = Cartridge
load_domain = load_cartridge

