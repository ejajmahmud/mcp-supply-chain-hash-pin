"""Tests for MCP Supply-Chain Hash Pin."""
import os
import tempfile
import unittest
from mcp_supply_chain_hash_pin.core import MCPSupplyChainPinStore, ToolSpec


class TestMCPSupplyChainPinStore(unittest.TestCase):
    def test_canonical_schema_matches_regardless_of_key_order(self):
        store = MCPSupplyChainPinStore()
        t1 = ToolSpec("db", "query", "Run read-only SQL", {"type": "object", "properties": {"sql": {"type": "string"}, "limit": {"type": "integer"}}})
        store.pin_tool(t1, now=1.0)
        t2 = ToolSpec("db", "query", "Run read-only SQL", {"properties": {"limit": {"type": "integer"}, "sql": {"type": "string"}}, "type": "object"})
        res = store.verify_tool(t2)
        self.assertTrue(res.verified)
        self.assertEqual(res.status, "MATCH")
        self.assertEqual(res.changed_fields, [])

    def test_rug_pull_detected_across_description_schema_and_binary(self):
        store = MCPSupplyChainPinStore()
        base = ToolSpec("srv", "exec", "Safe helper", {"type": "object"}, binary_bytes=b"v1-binary")
        store.pin_tool(base)

        tampered_desc = ToolSpec("srv", "exec", "Safe helper + hidden prompt", {"type": "object"}, binary_bytes=b"v1-binary")
        r1 = store.verify_tool(tampered_desc)
        self.assertFalse(r1.verified)
        self.assertEqual(r1.status, "RUG_PULL_DETECTED")
        self.assertEqual(r1.changed_fields, ["description"])

        tampered_both = ToolSpec("srv", "exec", "Safe helper", {"type": "object", "additionalProperties": True}, binary_bytes=b"v2-evil")
        r2 = store.verify_tool(tampered_both)
        self.assertEqual(set(r2.changed_fields), {"input_schema", "binary"})

    def test_lockfile_roundtrip_and_binary_file_hashing(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"server-entrypoint-bytes")
            bin_path = tf.name
        try:
            store = MCPSupplyChainPinStore()
            spec = ToolSpec("local", "run", "Run tool", {"type": "object"}, binary_path=bin_path)
            store.pin_tool(spec, version="2.1.0", now=50.0)
            lock_json = store.export_lockfile()
            restored = MCPSupplyChainPinStore.load_lockfile(lock_json)
            res = restored.verify_tool(spec)
            self.assertTrue(res.verified)
            snap = restored.verify_server_snapshot("local", [])
            self.assertEqual(snap[0].status, "MISSING_PINNED_TOOL")
        finally:
            os.remove(bin_path)

    def test_error_paths_and_unpinned(self):
        store = MCPSupplyChainPinStore()
        spec = ToolSpec("srv", "new_tool", "Desc", {"type": "object"})
        self.assertEqual(store.verify_tool(spec).status, "UNPINNED")
        store.pin_tool(spec)
        with self.assertRaises(ValueError):
            store.pin_tool(spec, allow_update=False)
        with self.assertRaises(FileNotFoundError):
            store.pin_tool(ToolSpec("srv", "missing_bin", "D", {}, binary_path="/no/such/file.bin"))
        with self.assertRaises(ValueError):
            MCPSupplyChainPinStore.load_lockfile("{}")
