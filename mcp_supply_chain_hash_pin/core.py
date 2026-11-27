"""SHA-256 pinning and rug-pull verification for MCP tool definitions and binaries."""
import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class ToolSpec:
    server_name: str
    tool_name: str
    description: str
    input_schema: Dict[str, Any]
    binary_bytes: Optional[bytes] = None
    binary_path: Optional[str] = None


@dataclass
class PinRecord:
    server_name: str
    tool_name: str
    description_sha256: str
    schema_sha256: str
    binary_sha256: Optional[str]
    definition_sha256: str
    version: str
    pinned_at: float


@dataclass
class VerificationResult:
    server_name: str
    tool_name: str
    verified: bool
    status: str
    changed_fields: List[str]
    expected_digest: Optional[str]
    actual_digest: str


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class MCPSupplyChainPinStore:
    """Pins canonical digests of MCP tools and detects post-approval tampering."""

    def __init__(self) -> None:
        self._pins: Dict[Tuple[str, str], PinRecord] = {}

    def _compute_digests(self, spec: ToolSpec) -> Tuple[str, str, Optional[str], str]:
        if not spec.server_name or not spec.tool_name:
            raise ValueError("server_name and tool_name must be non-empty")
        desc_hash = sha256_text(spec.description)
        schema_hash = sha256_text(canonical_json(spec.input_schema))

        bin_hash: Optional[str] = None
        if spec.binary_bytes is not None:
            bin_hash = sha256_bytes(spec.binary_bytes)
        elif spec.binary_path is not None:
            path = Path(spec.binary_path)
            if not path.is_file():
                raise FileNotFoundError(f"MCP binary not found: {spec.binary_path}")
            h = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    h.update(chunk)
            bin_hash = h.hexdigest()

        composite_payload = canonical_json(
            {
                "server": spec.server_name,
                "tool": spec.tool_name,
                "description_sha256": desc_hash,
                "schema_sha256": schema_hash,
                "binary_sha256": bin_hash,
            }
        )
        return desc_hash, schema_hash, bin_hash, sha256_text(composite_payload)

    def pin_tool(
        self,
        spec: ToolSpec,
        version: str = "1.0.0",
        allow_update: bool = False,
        now: Optional[float] = None,
    ) -> PinRecord:
        key = (spec.server_name, spec.tool_name)
        if key in self._pins and not allow_update:
            raise ValueError(f"Tool already pinned: {spec.server_name}/{spec.tool_name}")
        desc_h, schema_h, bin_h, def_h = self._compute_digests(spec)
        record = PinRecord(
            server_name=spec.server_name,
            tool_name=spec.tool_name,
            description_sha256=desc_h,
            schema_sha256=schema_h,
            binary_sha256=bin_h,
            definition_sha256=def_h,
            version=version,
            pinned_at=time.time() if now is None else now,
        )
        self._pins[key] = record
        return record

    def verify_tool(self, spec: ToolSpec) -> VerificationResult:
        key = (spec.server_name, spec.tool_name)
        desc_h, schema_h, bin_h, def_h = self._compute_digests(spec)
        pin = self._pins.get(key)
        if pin is None:
            return VerificationResult(
                server_name=spec.server_name,
                tool_name=spec.tool_name,
                verified=False,
                status="UNPINNED",
                changed_fields=[],
                expected_digest=None,
                actual_digest=def_h,
            )

        changed: List[str] = []
        if desc_h != pin.description_sha256:
            changed.append("description")
        if schema_h != pin.schema_sha256:
            changed.append("input_schema")
        if bin_h != pin.binary_sha256:
            changed.append("binary")

        if not changed and def_h == pin.definition_sha256:
            return VerificationResult(
                server_name=spec.server_name,
                tool_name=spec.tool_name,
                verified=True,
                status="MATCH",
                changed_fields=[],
                expected_digest=pin.definition_sha256,
                actual_digest=def_h,
            )

        return VerificationResult(
            server_name=spec.server_name,
            tool_name=spec.tool_name,
            verified=False,
            status="RUG_PULL_DETECTED",
            changed_fields=changed or ["definition"],
            expected_digest=pin.definition_sha256,
            actual_digest=def_h,
        )

    def verify_server_snapshot(self, server_name: str, tools: List[ToolSpec]) -> List[VerificationResult]:
        results = [self.verify_tool(t) for t in tools if t.server_name == server_name]
        present = {(t.server_name, t.tool_name) for t in tools if t.server_name == server_name}
        for (srv, tool_name), pin in sorted(self._pins.items()):
            if srv == server_name and (srv, tool_name) not in present:
                results.append(
                    VerificationResult(
                        server_name=srv,
                        tool_name=tool_name,
                        verified=False,
                        status="MISSING_PINNED_TOOL",
                        changed_fields=["removed"],
                        expected_digest=pin.definition_sha256,
                        actual_digest="",
                    )
                )
        return results

    def export_lockfile(self) -> str:
        records = [asdict(self._pins[k]) for k in sorted(self._pins.keys())]
        return json.dumps({"lock_version": 1, "pins": records}, indent=2, sort_keys=True)

    @classmethod
    def load_lockfile(cls, raw_json: str) -> "MCPSupplyChainPinStore":
        data = json.loads(raw_json)
        if not isinstance(data, dict) or "pins" not in data:
            raise ValueError("Invalid lockfile format")
        store = cls()
        for item in data["pins"]:
            rec = PinRecord(**item)
            store._pins[(rec.server_name, rec.tool_name)] = rec
        return store
