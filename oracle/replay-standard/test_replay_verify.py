"""Tests du verificateur de reference : faux noeuds locaux, aucune requete hors de la machine."""
import copy, datetime, http.server, io, json, os, subprocess, sys, tempfile, threading, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import replay_verify as rv  # noqa: E402

GOOD = "0x" + "00" * 31 + "07"; BAD = "0x" + "00" * 31 + "08"


def node(chain="0x1", value=GOOD, fail=False):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if fail: self.send_response(500); self.end_headers(); return
            res = {"eth_chainId": chain, "eth_call": value}.get(b["method"])
            o = json.dumps({"jsonrpc": "2.0", "id": b["id"], "result": res}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(o))); self.end_headers(); self.wfile.write(o)
    s = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, "http://127.0.0.1:%d/" % s.server_address[1]


def rec(nodes, expected=GOOD, **kw):
    r = {"id": "R", "claim": "c", "network": {"name": "n", "chainId": 1}, "point": {"kind": "block", "number": 5},
         "replay": {"method": "eth_call", "params": [{"to": "0x" + "11" * 20, "data": "0x"}, "BLOCK"], "nodes": nodes}, "expires": {"valid_until": "2099-01-01T00:00Z"},
         "state": {"read": True}, "expected": {"value": expected}}
    r.update(kw); return r


def verdict(r, offline=False, now=None):
    res, _ = rv.run({"standard": rv.STANDARD, "records": [r]}, offline=offline, now=now, out=io.StringIO(), policy="local-test"); return res[0][1], res[0][2]


class TestVerdicts(unittest.TestCase):
    def test_equal_on_two_nodes_is_ok_without_flag_and_one_node_is_flagged(self):
        s1, u1 = node(); s2, u2 = node()
        v, d = verdict(rec([u1, u2])); self.assertEqual((v, d["flags"]), ("OK", []))
        v, d = verdict(rec([u1, "http://127.0.0.1:9/"])); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))
        s1.shutdown(); s2.shutdown()

    def test_a_planted_false_value_on_every_node_is_a_difference(self):
        s1, u1 = node(value=BAD); s2, u2 = node(value=BAD)
        v, _ = verdict(rec([u1, u2])); self.assertEqual(v, "DIFFERENCE")
        s1.shutdown(); s2.shutdown()

    def test_two_nodes_that_disagree_give_unread_not_difference(self):   # la regle de desaccord du verificateur (UNREAD) ; les specs du Board et du navigateur ne sont pas testees ici
        s1, u1 = node(); s2, u2 = node(value=BAD)
        v, d = verdict(rec([u1, u2])); self.assertEqual(v, "UNREAD"); self.assertIn("disagree", d["cause"])
        s1.shutdown(); s2.shutdown()

    def test_a_silent_node_gives_unread_never_ok_never_a_zero(self):
        v, d = verdict(rec(["http://127.0.0.1:9/"])); self.assertEqual(v, "UNREAD"); self.assertNotIn("value", d)
        s, u = node(fail=True); v, _ = verdict(rec([u])); self.assertEqual(v, "UNREAD"); s.shutdown()

    def test_a_node_on_the_wrong_chain_is_discarded(self):
        s1, u1 = node(chain="0x2", value=BAD); s2, u2 = node()
        v, d = verdict(rec([u1, u2])); self.assertEqual(v, "OK"); self.assertEqual(d["nodes"][0]["unusable"], "wrong_chainId")
        v, _ = verdict(rec([u1])); self.assertEqual(v, "UNREAD")
        s1.shutdown(); s2.shutdown()

    def test_an_expired_record_is_unread_not_replayed(self):
        s, u = node(); r = rec([u]); r["expires"]["valid_until"] = "2020-01-01T00:00Z"
        v, d = verdict(r); self.assertEqual((v, d["cause"]), ("UNREAD", "expired")); s.shutdown()

    def test_a_record_marked_not_read_stays_unread(self):
        r = rec(["http://127.0.0.1:9/"]); del r["expected"]; r["state"] = {"read": False, "cause": "the node pruned this block"}
        v, d = verdict(r); self.assertEqual((v, d["cause"]), ("UNREAD", "the node pruned this block"))

    def test_at_latest_replays_the_current_value_and_a_move_is_flagged(self):
        s, u = node(value=BAD); r = rec([u]); r["replay"]["at"] = "latest"
        v, d = verdict(r); self.assertEqual(v, "DIFFERENCE"); self.assertIn("current_value_moved_since_the_point", d["flags"]); s.shutdown()

    def test_a_solana_record_is_identified_by_its_genesis_hash(self):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                res = {"getGenesisHash": "GENESIS"}.get(b["method"], {"value": {"data": {"parsed": {"info": {"authority": "AuthKey"}}}}})
                o = json.dumps({"jsonrpc": "2.0", "id": 1, "result": res}).encode(); self.send_response(200); self.send_header("Content-Length", str(len(o))); self.end_headers(); self.wfile.write(o)
        s = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
        u = "http://127.0.0.1:%d/" % s.server_address[1]
        r = rec([u], expected="AuthKey"); r["network"] = {"name": "x", "genesisHash": "GENESIS"}; r["point"] = {"kind": "slot", "number": 7}
        r["replay"].update(method="getAccountInfo", params=["Prog", {"encoding": "jsonParsed"}], select=["value", "data", "parsed", "info", "authority"], at="latest")
        self.assertEqual(verdict(r)[0], "OK")
        r["network"]["genesisHash"] = "OTHER"; self.assertEqual(verdict(r)[0], "UNREAD")
        r["network"]["genesisHash"] = "GENESIS"; r["expected"]["value"] = "authkey"; self.assertEqual(verdict(r)[0], "DIFFERENCE")   # une adresse base58 se compare EXACTEMENT : la casse compte
        s.shutdown()

    def test_a_floor_holds_when_the_value_is_at_or_above_it_and_breaks_below(self):
        v = "0x" + "00" * 30 + "0a00"        # 2560
        s, u = node(value=v)
        for want, how, verdict_wanted in (("0x0a00", "gte", "OK"), ("0x0900", "gte", "OK"), ("0x0b00", "gte", "DIFFERENCE"), ("0x0b00", "lte", "OK"), ("0x0900", "lte", "DIFFERENCE"), ("0x0a00", "equal", "DIFFERENCE")):
            r = rec([u], expected=want); r["expected"]["compare"] = how
            self.assertEqual(verdict(r)[0], verdict_wanted, (want, how))
        s.shutdown()

    def test_a_value_that_is_not_a_number_cannot_satisfy_a_floor(self):
        s, u = node(value="not-a-number"); r = rec([u], expected="0x01"); r["expected"]["compare"] = "gte"
        self.assertEqual(verdict(r)[0], "UNREAD"); s.shutdown()

    def test_an_unknown_comparison_is_refused(self):
        r = rec(["http://x/"]); r["expected"]["compare"] = "approximately"
        with self.assertRaises(rv.Invalid): rv.check_record(r)

    def test_hex_case_does_not_matter(self):
        s, u = node(value="0xAB"); r = rec([u], expected="0xab")
        self.assertEqual(verdict(r)[0], "OK"); s.shutdown()

    def test_select_picks_a_field_of_the_result(self):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                res = {"eth_chainId": "0x1"}.get(b["method"], {"value": {"owner": "0xAA"}})
                o = json.dumps({"jsonrpc": "2.0", "id": 1, "result": res}).encode(); self.send_response(200); self.send_header("Content-Length", str(len(o))); self.end_headers(); self.wfile.write(o)
        s = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
        r = rec(["http://127.0.0.1:%d/" % s.server_address[1]], expected="0xaa"); r["replay"]["select"] = ["value", "owner"]
        self.assertEqual(verdict(r)[0], "OK"); s.shutdown()


class TestFormat(unittest.TestCase):
    def bad(self, mutate):
        r = rec(["http://x/"]); mutate(r)
        with self.assertRaises(rv.Invalid): rv.check_record(r)

    def test_each_required_key_is_required(self):   # les cles exigees par le format : id et claim (qui ne sont pas des champs du texte) et les cinq blocs network, point, replay, expires, state ; la piece brute est facultative au format
        for k in ("id", "claim", "network", "point", "replay", "expires", "state"):
            self.bad(lambda r, k=k: r.pop(k))

    def test_latest_is_not_a_named_point(self):
        self.bad(lambda r: r["point"].update(number="latest"))

    def test_the_chain_id_is_required_and_an_integer(self):
        self.bad(lambda r: r["network"].update(chainId="1"))

    def test_a_write_method_is_refused(self):
        self.bad(lambda r: r["replay"].update(method="eth_sendRawTransaction"))

    def test_a_not_read_record_carries_no_expected_value(self):
        self.bad(lambda r: r.update(state={"read": False, "cause": "x"}))   # expected est encore la : refus
        self.bad(lambda r: (r.pop("expected"), r.update(state={"read": False})))   # pas de cause : refus

    def test_a_read_record_carries_an_expected_value(self):
        self.bad(lambda r: r.pop("expected"))


class TestRawEvidence(unittest.TestCase):
    def doc(self):
        resp = {"https://a/": json.dumps({"result": GOOD}), "https://b/": json.dumps({"result": GOOD})}
        r = rec(["https://a/", "https://b/"]); r["raw"] = {"responses": resp, "sha256": rv.raw_digest(resp)}; return r

    def test_the_raw_evidence_is_checked_offline(self):
        self.assertEqual(verdict(self.doc(), offline=True)[0], "OK")

    def test_a_tampered_raw_response_is_a_difference(self):
        r = self.doc(); r["raw"]["responses"]["https://a/"] = json.dumps({"result": BAD}); self.assertEqual(verdict(r, offline=True)[0], "DIFFERENCE")

    def test_a_raw_response_that_disagrees_with_expected_is_a_difference_even_with_a_matching_digest(self):
        r = self.doc(); r["expected"]["value"] = BAD; self.assertEqual(verdict(r, offline=True)[0], "DIFFERENCE")

    def test_a_wrong_digest_is_a_difference_even_when_the_values_agree(self):
        r = self.doc(); r["raw"]["sha256"] = "0" * 64; v, d = verdict(r, offline=True)
        self.assertEqual(v, "DIFFERENCE"); self.assertIn("sha256", d["cause"])

    def test_an_error_answer_in_the_raw_evidence_does_not_count_and_does_not_contradict(self):
        r = self.doc(); r["raw"]["responses"]["https://b/"] = json.dumps({"error": {"code": -32000, "message": "range too large"}}); r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"])
        self.assertEqual(verdict(r, offline=True)[0], "OK")

    def test_raw_evidence_made_only_of_errors_is_unread(self):
        r = self.doc(); r["raw"]["responses"] = {"https://a/": json.dumps({"error": {"code": 1}})}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"])
        self.assertEqual(verdict(r, offline=True)[0], "UNREAD")

    def test_no_raw_evidence_is_unread_offline(self):
        r = self.doc(); del r["raw"]; self.assertEqual(verdict(r, offline=True)[0], "UNREAD")


class TestCounts(unittest.TestCase):
    def test_an_unread_record_is_counted_as_unread_and_not_as_ok(self):
        res, cnt = rv.run({"standard": rv.STANDARD, "records": [rec(["http://127.0.0.1:9/"])]}, out=io.StringIO(), policy="local-test")
        self.assertEqual(cnt, {"OK": 0, "DIFFERENCE": 0, "UNREAD": 1})


class TestCommand(unittest.TestCase):
    def test_the_self_test_command_plants_a_false_value_and_sees_it(self):
        p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "replay_verify.py"), "--self-test"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr); self.assertIn("fausse valeur plantee=DIFFERENCE", p.stdout)

    def test_exit_codes(self):
        import tempfile
        old = os.environ.get("REPLAY_VERIFY_ALLOW_LOCAL"); os.environ["REPLAY_VERIFY_ALLOW_LOCAL"] = "1"   # exige par --allow-local-nodes depuis la correction P2-22 ; remis en etat a la fin
        self.addCleanup(lambda: os.environ.pop("REPLAY_VERIFY_ALLOW_LOCAL", None) if old is None else os.environ.__setitem__("REPLAY_VERIFY_ALLOW_LOCAL", old))
        s, u = node(value=BAD); d = tempfile.mkdtemp()
        f = os.path.join(d, "a.json"); json.dump({"standard": rv.STANDARD, "records": [rec([u])]}, open(f, "w"))
        self.assertEqual(rv.main([f, "--allow-local-nodes"]), 1)
        g = os.path.join(d, "b.json"); json.dump({"standard": "x", "records": []}, open(g, "w")); self.assertEqual(rv.main([g, "--allow-local-nodes"]), 2)
        r = rec(["http://127.0.0.1:9/"]); h = os.path.join(d, "c.json"); json.dump({"standard": rv.STANDARD, "records": [r]}, open(h, "w"))
        self.assertEqual(rv.main([h, "--allow-local-nodes"]), 0); self.assertEqual(rv.main([h, "--allow-local-nodes", "--strict"]), 3); s.shutdown()


class TestWhitelistAndClosedNodes(unittest.TestCase):
    """Liste blanche de methodes, parametres bornes, liste fermee de noeuds, transport durci. Aucun test ne touche le reseau : rv.rpc est remplace."""
    def setUp(self):
        self.calls = []; self.orig = rv.rpc
        def fake(url, method, params, timeout=20):
            self.calls.append((url, method))
            return {"result": "0x1"} if method == "eth_chainId" else {"result": GOOD}
        rv.rpc = fake
    def tearDown(self): rv.rpc = self.orig
    def refused(self, method, params=None):
        r = rec(["https://ethereum-rpc.publicnode.com"]); r["replay"]["method"] = method; r["replay"]["params"] = params if params is not None else []
        r["replay"]["at"] = "latest"   # replayed at the present: the named-point rule cannot refuse in its place, only the rule under test can
        with self.assertRaises(rv.Invalid): rv.check_record(r)
    def test_unknown_and_write_methods_are_refused(self):
        for m in ("eth_sendRawTransaction", "ETH_SENDRAWTRANSACTION", "eth_sendRawTransactionSync", "eth_sendTransaction", "eth_foo", "debug_traceCall", "personal_sign", "sendTransaction", "requestAirdrop", "eth_call ", "eth_call\x00x", "", "eth_getProof"): self.refused(m)
    def test_a_non_string_method_is_refused(self): self.refused(["eth_call"])
    def test_every_whitelisted_method_with_good_parameters_is_accepted(self):
        a = "0x" + "11" * 20
        for m, p in (("eth_call", [{"to": a, "data": "0x8da5cb5b"}, "BLOCK"]), ("eth_getCode", [a, "BLOCK"]), ("eth_getStorageAt", [a, "0x" + "00" * 32, "BLOCK"]), ("eth_chainId", []), ("eth_getBlockByNumber", ["BLOCK", False]),
                     ("eth_getLogs", [{"address": a, "fromBlock": "0x10", "toBlock": "BLOCK", "topics": []}]), ("getAccountInfo", [a]), ("getGenesisHash", [])):
            r = rec(["https://ethereum-rpc.publicnode.com"]); r["replay"]["method"] = m; r["replay"]["params"] = p
            if "BLOCK" not in str(p): r["replay"]["at"] = "latest"   # a method without a block parameter can only be replayed at the present
            rv.check_record(r)
    def test_a_log_window_is_bounded(self):
        a = "0x" + "11" * 20
        self.refused("eth_getLogs", [{"address": a, "fromBlock": "0x0", "toBlock": hex(rv.MAX_LOG_RANGE + 1)}]); self.refused("eth_getLogs", [{"address": a, "fromBlock": "earliest", "toBlock": "BLOCK"}])
        self.refused("eth_getLogs", [{"address": a, "fromBlock": "0x1", "toBlock": "latest"}]); self.refused("eth_getLogs", [{"fromBlock": "0x1", "toBlock": "0x2", "extra": 1}]); self.refused("eth_getLogs", [])
    def test_a_log_window_made_too_wide_by_the_named_block_is_unread_before_any_call(self):
        r = rec(["https://ethereum-rpc.publicnode.com"]); r["replay"]["method"] = "eth_getLogs"; r["replay"]["params"] = [{"fromBlock": "0x1", "toBlock": "BLOCK"}]; r["point"] = {"kind": "block", "number": rv.MAX_LOG_RANGE + 100}
        rv.check_record(r); v, d = rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc)); self.assertEqual(v, "UNREAD"); self.assertEqual(self.calls, [])
    def test_a_block_is_read_without_its_transactions(self): self.refused("eth_getBlockByNumber", ["0x1", True]); self.refused("eth_getBlockByNumber", ["0x1"])
    def test_call_data_is_bounded_and_the_call_has_to_and_data_only(self):
        a = "0x" + "11" * 20
        self.refused("eth_call", [{"to": a, "data": "0x" + "00" * 1025}, "BLOCK"]); self.refused("eth_call", [{"to": a, "data": "0x", "value": "0x1"}, "BLOCK"]); self.refused("eth_call", [])
    def test_a_record_over_the_size_cap_is_refused(self):
        r = rec(["https://ethereum-rpc.publicnode.com"]); r["claim"] = "x" * (rv.MAX_RECORD_BYTES + 10)
        with self.assertRaises(rv.Invalid): rv.check_record(r)
    def test_the_transport_refuses_a_method_outside_the_whitelist_even_when_called_directly(self):
        rv.rpc = self.orig
        with self.assertRaises(ValueError): rv.rpc("https://ethereum-rpc.publicnode.com", "eth_sendRawTransaction", ["0x"])
    def test_a_node_named_by_the_record_is_never_called_by_default(self):
        r = rec(["https://evil.example/collect", "http://127.0.0.1:1/", "file:///etc/passwd"]); v, d = rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc))
        self.assertTrue(self.calls and all(u in rv.ALLOWED_NODES for u, _ in self.calls), self.calls); self.assertEqual(v, "OK"); self.assertIn("noeud_de_l_enregistrement_ignore", d["flags"])
    def test_a_network_without_a_node_in_the_closed_list_is_unread_and_calls_nothing(self):
        r = rec(["https://evil.example/collect"]); r["network"] = {"name": "n", "chainId": 31337}; v, d = rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc))
        self.assertEqual((v, self.calls), ("UNREAD", [])); self.assertEqual(d["ignored_nodes"], ["https://evil.example/collect"])
    def test_trust_policy_refuses_http_loopback_private_and_odd_schemes(self):
        for u in ("http://example.com/", "https://127.0.0.1/", "https://localhost/", "https://10.0.0.5/", "https://169.254.169.254/latest/meta-data", "https://[::1]/", "file:///etc/passwd", "ftp://example.com/", "https://"): self.assertFalse(rv.host_is_public(u), u)
    def test_trust_policy_keeps_nothing_it_refuses(self):
        r = rec(["http://127.0.0.1:1/", "https://127.0.0.1/"]); self.assertEqual(rv.select_nodes(r, "trust"), ([], ["http://127.0.0.1:1/", "https://127.0.0.1/"]))
    def test_an_unknown_policy_is_an_error_not_a_default(self):
        with self.assertRaises(ValueError): rv.select_nodes(rec(["https://x.example"]), "open")
    def test_a_file_with_a_local_node_gets_no_call_and_unread_by_default_and_the_option_alone_does_not_open_it(self):
        calls = []; rv.rpc = lambda *a, **k: calls.append(a) or {"result": GOOD}
        f = os.path.join(tempfile.mkdtemp(), "a.json"); json.dump({"standard": rv.STANDARD, "records": [rec(["http://127.0.0.1:9/"], network={"name": "unknown", "chainId": 777777})]}, open(f, "w"))   # un reseau que la liste fermee ne connait pas
        old = os.environ.pop("REPLAY_VERIFY_ALLOW_LOCAL", None)
        try:
            self.assertEqual(rv.main([f, "--strict"]), 3); self.assertEqual(calls, [])   # liste fermee : reseau inconnu, UNREAD, aucun appel
            self.assertEqual(rv.main([f, "--allow-local-nodes"]), 2); self.assertEqual(calls, [])   # l'option sans la variable d'environnement est refusee avant tout appel
        finally:
            if old is not None: os.environ["REPLAY_VERIFY_ALLOW_LOCAL"] = old
    def test_the_transport_is_built_with_no_proxy_and_no_redirect(self):
        built = []; orig = rv.urllib.request.build_opener
        class Stop(Exception): pass
        def spy(*handlers): built.append(handlers); raise Stop()
        rv.urllib.request.build_opener = spy; rv.rpc = self.orig
        try:
            with self.assertRaises(Stop): rv.rpc("https://x.example", "eth_blockNumber", [])
        finally: rv.urllib.request.build_opener = orig
        proxies = [h for h in built[0] if isinstance(h, rv.urllib.request.ProxyHandler)]
        self.assertEqual(len(proxies), 1); self.assertEqual(proxies[0].proxies, {}); self.assertIn(rv._NoRedirect, built[0])
        self.assertIsNone(rv._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://evil.example"))
    def test_the_response_is_read_with_a_bound_and_refused_beyond_it(self):
        rv.rpc = self.orig; seen = []
        class Resp:
            def __init__(s, n): s.n = n
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s, n=-1): seen.append(n); return b"x" * s.n
        class Op:
            def __init__(s, n): s.n = n
            def open(s, req, timeout=None): s.t = timeout; return Resp(s.n)
        orig = rv.urllib.request.build_opener
        try:
            rv.urllib.request.build_opener = lambda *a, **k: Op(2)
            self.assertRaises(ValueError, lambda: rv.rpc("https://ethereum-rpc.publicnode.com", "eth_chainId", []))   # "xx" n'est pas du JSON
            rv.urllib.request.build_opener = lambda *a, **k: Op(rv.MAX_RESPONSE_BYTES + 1)
            with self.assertRaises(ValueError) as cm: rv.rpc("https://ethereum-rpc.publicnode.com", "eth_chainId", [])
            self.assertIn("larger", str(cm.exception)); self.assertEqual(seen[-1], rv.MAX_RESPONSE_BYTES + 1)
        finally: rv.urllib.request.build_opener = orig


class TestGenesisBlockHash(unittest.TestCase):
    """Un chainId n'est pas unique : le hash du bloc 0 peut etre exige (network.genesisBlockHash)."""
    H1 = "0x" + "11" * 32; H2 = "0x" + "22" * 32
    def setUp(self):
        self.orig = rv.rpc
        def fake(url, method, params, timeout=20):
            if method == "eth_chainId": return {"result": "0x1"}
            if method == "eth_getBlockByNumber": return {"result": {"hash": self.H1 if "good" in url else self.H2}}
            return {"result": GOOD}
        rv.rpc = fake
    def tearDown(self): rv.rpc = self.orig
    def run_rec(self, genesis, nodes):
        r = rec(nodes); r["network"] = dict(r["network"], genesisBlockHash=genesis); rv.check_record(r); return rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc), "local-test")
    def test_a_node_of_the_named_network_is_used(self): v, d = self.run_rec(self.H1, ["http://good-a/", "http://good-b/"]); self.assertEqual(v, "OK")
    def test_a_node_with_the_same_chainid_but_another_genesis_is_set_aside(self):
        v, d = self.run_rec(self.H1, ["http://good-a/", "http://other-b/"]); self.assertEqual(v, "OK"); self.assertEqual([x.get("unusable") for x in d["nodes"]], [None, "wrong_genesis"]); self.assertIn("un_seul_noeud", d["flags"])
    def test_when_every_node_has_another_genesis_the_record_is_unread(self): v, d = self.run_rec(self.H1, ["http://other-a/", "http://other-b/"]); self.assertEqual(v, "UNREAD")
    def test_a_malformed_genesis_hash_is_refused(self):
        for g in ("0x12", "zz" * 32, 5):
            r = rec(["http://good-a/"]); r["network"] = dict(r["network"], genesisBlockHash=g)
            with self.assertRaises(rv.Invalid): rv.check_record(r)
    def test_a_record_without_it_is_unchanged(self): self.assertEqual(rv.replay_one(rec(["http://other-a/"]), datetime.datetime.now(datetime.timezone.utc), "local-test")[0], "OK")


class TestOpusCorrections(unittest.TestCase):
    """Les corrections de la relecture neuve du 14/11 (P0-3, P1-5, P1-6, P1-7, P1-12, P1-17, P2-22). Aucun reseau : rv.rpc est remplace."""
    FUTURE = datetime.datetime(2100, 1, 1, tzinfo=datetime.timezone.utc)
    def setUp(self):
        self.orig = rv.rpc; self.answers = {}
        def fake(url, method, params, timeout=20):
            if method == "eth_chainId": return {"result": "0x1"}
            a = self.answers[url]
            if isinstance(a, Exception): raise a
            return a
        rv.rpc = fake
    def tearDown(self): rv.rpc = self.orig
    def online(self, answers, **kw):
        self.answers = answers; r = rec(list(answers), **kw); return rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc), "local-test")
    def test_offline_applies_the_expiry(self):
        r = rec(["http://x/"]); r["raw"] = {"responses": {"http://x/": json.dumps({"result": GOOD})}}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"])
        self.assertEqual(rv.verify_offline(r)[0], "OK"); v, d = rv.verify_offline(r, self.FUTURE); self.assertEqual((v, d["cause"]), ("UNREAD", "expired"))
    def test_a_node_answering_0x_or_null_makes_the_record_unread_not_ok(self):
        for bad in ("0x", None):
            v, d = self.online({"http://a/": {"result": GOOD}, "http://b/": {"result": bad}}); self.assertEqual(v, "UNREAD", bad); self.assertIn("form", d["cause"])
    def test_empty_code_is_a_value_for_eth_getcode_only(self):
        r = rec(["http://a/", "http://b/"], expected="0x"); r["replay"].update(method="eth_getCode", params=["0x" + "11" * 20, "BLOCK"]); self.answers = {"http://a/": {"result": "0x"}, "http://b/": {"result": "0x"}}
        self.assertEqual(rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc), "local-test")[0], "OK")
    def test_a_missing_selected_field_is_unread_not_ok(self):
        r = rec(["http://a/", "http://b/"]); r["replay"]["select"] = ["x"]; self.answers = {"http://a/": {"result": {"x": GOOD}}, "http://b/": {"result": {"y": GOOD}}}
        self.assertEqual(rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc), "local-test")[0], "UNREAD")
    def test_a_node_error_is_an_absence_not_a_disagreement(self):
        v, d = self.online({"http://a/": {"result": GOOD}, "http://b/": {"error": {"message": "limit"}}}); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))
    def test_offline_gives_the_same_verdicts_as_online_for_a_bad_form_and_a_mix(self):
        def raw_rec(a, b):
            r = rec(["http://a/", "http://b/"]); r["raw"] = {"responses": {"http://a/": json.dumps({"result": a}), "http://b/": json.dumps({"result": b})}}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"]); return r
        self.assertEqual(rv.verify_offline(raw_rec(GOOD, "0x"))[0], "UNREAD"); self.assertEqual(rv.verify_offline(raw_rec(GOOD, BAD))[0], "UNREAD"); self.assertEqual(rv.verify_offline(raw_rec(BAD, BAD))[0], "DIFFERENCE"); self.assertEqual(rv.verify_offline(raw_rec(GOOD, GOOD))[0], "OK")
    def test_a_failed_node_kept_in_the_raw_piece_with_its_error_does_not_count(self):
        r = rec(["http://a/", "http://b/"]); r["raw"] = {"responses": {"http://a/": json.dumps({"result": GOOD}), "http://b/": "ERROR: TimeoutError: timed out"}}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"])
        v, d = rv.verify_offline(r); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))
    def test_a_lying_node_with_the_honest_node_absent_decides_alone_and_the_line_says_one_node(self):
        for absent in ({"error": {"message": "pruned"}}, OSError("down")):
            v, d = self.online({"http://a/": {"result": BAD}, "http://b/": absent}); self.assertEqual((v, d["flags"]), ("DIFFERENCE", ["un_seul_noeud"]))
        v, d = self.online({"http://a/": {"result": BAD}, "http://b/": {"result": GOOD}}); self.assertEqual(v, "UNREAD")   # deux valeurs lisibles qui se contredisent : jamais DIFFERENCE
        v, d = self.online({"http://a/": {"result": BAD}, "http://b/": {"result": BAD}}); self.assertEqual((v, d["flags"]), ("DIFFERENCE", []))
    def test_the_one_node_flag_is_printed_on_a_difference_line_and_counted(self):
        self.answers = {"http://a/": {"result": BAD}, "http://b/": OSError("down")}; out = io.StringIO()
        res, cnt = rv.run({"standard": rv.STANDARD, "records": [rec(["http://a/", "http://b/"])]}, out=out, policy="local-test"); t = out.getvalue()
        self.assertEqual(cnt["DIFFERENCE"], 1); self.assertIn("[un_seul_noeud]", t); self.assertIn("dont 1 DIFFERENCE sur un seul noeud", t)
    def test_offline_a_difference_on_one_raw_answer_is_flagged_and_a_non_json_body_is_an_absence_like_online(self):
        def raw_rec(a, b):
            r = rec(["http://a/", "http://b/"]); r["raw"] = {"responses": {"http://a/": a, "http://b/": b}}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"]); return r
        v, d = rv.verify_offline(raw_rec(json.dumps({"result": BAD}), "ERROR: TimeoutError: timed out")); self.assertEqual((v, d["flags"]), ("DIFFERENCE", ["un_seul_noeud"]))
        v, d = rv.verify_offline(raw_rec(json.dumps({"result": GOOD}), "<html>502</html>")); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))
        self.assertEqual(rv.verify_offline(raw_rec("<html>a</html>", "<html>b</html>"))[0], "UNREAD")
    def test_the_generator_fallback_for_a_failed_solana_read_is_a_valid_unread_record_and_the_retracted_wording_is_gone(self):
        try:
            import faire_enregistrements as fe   # a besoin de web3 (hors bibliotheque standard : seul le generateur en a besoin, pas le verificateur)
        except ImportError:
            self.skipTest("web3 absent : le generateur ne peut pas etre importe ici (le verificateur n'en a pas besoin)")
        r = fe.solana_unread_record(Exception("down")); rv.check_record(r); self.assertFalse(r["state"]["read"]); self.assertEqual(r["point"]["kind"], "slot")
        v, d = verdict(r, now=datetime.datetime.now(datetime.timezone.utc)); self.assertEqual(v, "UNREAD")
        src = open(os.path.join(HERE, "faire_enregistrements.py"), encoding="utf-8").read()
        self.assertNotIn("one key", src); self.assertNotIn("one signature is enough", src)
        doc = json.load(open(os.path.join(HERE, "engagements-nos-oracles-14-11.json"), encoding="utf-8"))
        self.assertEqual([x["id"] for x in doc["records"] if "one key" in x["claim"] or "one signature" in x["claim"]], [])
    def test_a_node_named_twice_or_two_addresses_of_one_host_count_once_and_the_line_says_one_node(self):
        v, d = self.online({"http://a/": {"result": GOOD}}); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))
        self.answers = {"http://a/": {"result": BAD}}; r = rec(["http://a/", "http://a/", "http://a/x"]); v, d = rv.replay_one(r, datetime.datetime.now(datetime.timezone.utc), "local-test")
        self.assertEqual((v, d["flags"], len(d["nodes"])), ("DIFFERENCE", ["un_seul_noeud"], 1))
        both = rec(["https://rpc.testnet.chain.robinhood.com", "https://rpc.testnet.chain.robinhood.com/rpc"], network={"name": "r", "chainId": 46630}); urls, _ = rv.select_nodes(both, "closed"); self.assertEqual(len(urls), 1)
        orig = rv.host_is_public; rv.host_is_public = lambda u: True   # sans resolution DNS : le test ne sort pas de la machine
        try:
            for same in (["https://x.example/a", "https://x.example/b"], ["https://x.example", "https://x.example:443"], ["https://x.example", "https://user@x.example"], ["https://x.example", "https://X.Example."], ["http://x.example", "http://x.example:80/"]):
                self.assertEqual(len(rv.select_nodes(rec(same), "trust")[0]), 1, same)
            self.assertEqual(len(rv.select_nodes(rec(["https://x.example", "https://y.example"]), "trust")[0]), 2)       # deux noms d'hote : deux noeuds
            self.assertEqual(len(rv.select_nodes(rec(["https://x.example", "https://x.example:8443"]), "trust")[0]), 2)  # deux ports : deux noeuds
        finally: rv.host_is_public = orig
    def test_offline_the_same_node_written_in_two_ways_counts_once(self):
        r = rec(["https://x.example", "https://x.example:443"]); r["raw"] = {"responses": {"https://x.example": json.dumps({"result": GOOD}), "https://x.example:443": json.dumps({"result": GOOD})}}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"])
        v, d = rv.verify_offline(r); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))
    def test_a_record_replayed_at_its_named_point_must_read_that_point(self):
        def at_point(**kw):
            r = rec(["http://a/"]); r["replay"]["at"] = "point"; r.update(kw); return r
        rv.check_record(at_point())   # the normal record carries BLOCK : accepted
        for params in ([{"to": "0x" + "11" * 20, "data": "0x"}, "latest"], [{"to": "0x" + "11" * 20, "data": "0x"}], [{"to": "0x" + "11" * 20, "data": "0x"}, "safe"], [{"to": "0x" + "11" * 20, "data": "0x"}, "BLOCK", "latest"]):
            r = rec(["http://a/"]); r["replay"]["params"] = params
            with self.assertRaises(rv.Invalid, msg=str(params)): rv.check_record(r)
        sol = {"id": "S", "claim": "c", "network": {"name": "s", "genesisHash": "abc"}, "point": {"kind": "block", "number": 5}, "replay": {"method": "getAccountInfo", "params": ["x", "BLOCK"], "nodes": ["http://a/"], "at": "point"},
               "expires": {"valid_until": "2099-01-01T00:00Z"}, "state": {"read": True}, "expected": {"value": "v"}}
        with self.assertRaises(rv.Invalid): rv.check_record(sol)
        sol["replay"]["at"] = "latest"; sol["point"] = {"kind": "slot", "number": 5}; sol["replay"]["params"] = ["x"]; rv.check_record(sol)   # the same record read at the present is fine
        r = rec(["http://a/"]); r["replay"]["at"] = "latest"; r["replay"]["params"] = [{"to": "0x" + "11" * 20, "data": "0x"}, "latest"]; rv.check_record(r)   # at: latest may write latest
    def test_id_and_claim_are_non_empty_strings(self):
        for k, bad in (("id", 5), ("id", ""), ("claim", 7), ("claim", None)):
            r = rec(["http://a/"]); r[k] = bad
            with self.assertRaises(rv.Invalid, msg=k + repr(bad)): rv.check_record(r)
    def test_an_out_of_range_port_in_a_node_address_is_ignored_not_fatal_under_trust(self):
        self.assertFalse(rv.host_is_public("https://n.example:99999/a"))
        r = rec(["https://n.example:99999/a"]); urls, ignored = rv.select_nodes(r, "trust"); self.assertEqual((urls, ignored), ([], ["https://n.example:99999/a"]))
    def test_a_file_of_many_records_is_refused_for_a_duplicate_id_in_linear_time(self):
        import time
        recs = [dict(rec(["http://a/"]), id="R%d" % i) for i in range(60000)]; recs.append(dict(rec(["http://a/"]), id="R0")); t0 = time.time()
        with self.assertRaises(rv.Invalid): rv.run({"standard": rv.STANDARD, "records": recs}, out=io.StringIO(), policy="local-test")
        self.assertLess(time.time() - t0, 5)
    def test_two_records_with_the_same_id_refuse_the_whole_file(self):
        doc = {"standard": rv.STANDARD, "records": [rec(["http://a/"], id="X"), rec(["http://b/"], id="X")]}
        with self.assertRaises(rv.Invalid): rv.run(doc, out=io.StringIO(), policy="local-test")
        doc["records"][1]["id"] = "Y"; rv.run(doc, out=io.StringIO(), policy="local-test")
    def test_offline_a_json_body_that_is_not_an_object_or_that_carries_result_and_error_is_an_absence_like_online(self):
        def raw_rec(a, b):
            r = rec(["http://a/", "http://b/"]); r["raw"] = {"responses": {"http://a/": a, "http://b/": b}}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"]); return r
        for odd in ("5", "null", json.dumps({"result": BAD, "error": {"message": "x"}})):
            v, d = rv.verify_offline(raw_rec(json.dumps({"result": GOOD}), odd)); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]), odd)
        self.answers = {"http://a/": {"result": GOOD}, "http://b/": {"result": BAD, "error": {"message": "x"}}}
        v, d = rv.replay_one(rec(["http://a/", "http://b/"]), datetime.datetime.now(datetime.timezone.utc), "local-test"); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))   # en ligne : meme verdict
    def test_the_generator_fallbacks_keep_every_statement_as_a_valid_unread_record_and_never_overwrite_a_file(self):
        try:
            import faire_enregistrements as fe
        except ImportError:
            self.skipTest("web3 absent : le generateur ne peut pas etre importe ici (le verificateur n'en a pas besoin)")
        ev = fe.unread_oracle("Base Sepolia", 84532, "0x" + "11" * 20, "0x" + "22" * 20, RuntimeError("down")); self.assertEqual([r["id"] for r in ev], ["C-admin-base-sepolia", "C-updater-base-sepolia", "C-onekey-base-sepolia", "C-window-base-sepolia", "C-events-base-sepolia"])
        sol = fe.solana_unread_records(RuntimeError("down")); self.assertEqual([r["id"] for r in sol], ["C-solana-programdata", "C-solana-authority"])
        for r in ev + sol:
            rv.check_record(r); self.assertFalse(r["state"]["read"]); self.assertIn("read failed", r["state"]["cause"])
        res, cnt = rv.run({"standard": rv.STANDARD, "records": ev + sol}, out=io.StringIO(), policy="closed"); self.assertEqual((cnt["OK"], cnt["DIFFERENCE"], cnt["UNREAD"]), (0, 0, 7))
        exm = fe.unread_examples(RuntimeError("down")); self.assertEqual([r["id"] for r in exm], ["E1", "E2", "E3"])
        for r in exm: rv.check_record(r); self.assertFalse(r["state"]["read"])
        unk = fe.unread_oracle("Unknown Net", 424242, "0x" + "11" * 20, "0x" + "22" * 20, RuntimeError("no node")); [rv.check_record(r) for r in unk]   # un reseau que le fichier des noeuds ne connait pas : des noeuds de secours non vides, le fichier reste valide
        rv.run({"standard": rv.STANDARD, "records": exm + ev + sol + unk}, out=io.StringIO(), policy="closed")
        d = tempfile.mkdtemp(); f = os.path.join(d, "e.json"); fe.write_new(f, {"standard": rv.STANDARD, "records": sol}); before = open(f).read()
        with self.assertRaises(SystemExit): fe.write_new(f, {"standard": rv.STANDARD, "records": ev})
        self.assertEqual(open(f).read(), before)
    def test_offline_two_raw_answers_from_one_host_count_as_one_node_like_online(self):
        r = rec(["https://rpc.testnet.chain.robinhood.com", "https://rpc.testnet.chain.robinhood.com/rpc"]); r["raw"] = {"responses": {"https://rpc.testnet.chain.robinhood.com": json.dumps({"result": GOOD}), "https://rpc.testnet.chain.robinhood.com/rpc": json.dumps({"result": GOOD})}}
        r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"]); v, d = rv.verify_offline(r); self.assertEqual((v, d["flags"]), ("OK", ["un_seul_noeud"]))
        r = rec(["http://a/", "http://b/"]); r["raw"] = {"responses": {"http://a/": json.dumps({"result": GOOD}), "http://b/": json.dumps({"result": GOOD})}}; r["raw"]["sha256"] = rv.raw_digest(r["raw"]["responses"])
        v, d = rv.verify_offline(r); self.assertEqual((v, d["flags"]), ("OK", []))
    def test_the_one_node_flag_is_printed_on_the_ok_line_and_counted(self):
        self.answers = {"http://a/": {"result": GOOD}, "http://b/": OSError("down")}; out = io.StringIO()
        rv.run({"standard": rv.STANDARD, "records": [rec(["http://a/", "http://b/"])]}, out=out, policy="local-test"); t = out.getvalue()
        self.assertIn("[un_seul_noeud]", t); self.assertIn("dont 1 OK sur un seul noeud", t)
    def test_points_that_cannot_be_replayed_are_refused_at_the_format(self):
        for pt in ({"kind": "utc", "number": 5}, {"kind": "commit", "number": 5}, {"kind": "block", "number": "0xLATEST"}, {"kind": "block", "number": "latest"}, {"kind": "block", "number": -1}, {"kind": "block", "number": True}):
            with self.assertRaises(rv.Invalid): rv.check_record(rec(["http://a/"], point=pt))
        r = rec(["http://a/"], point={"kind": "slot", "number": 7})   # at: point par defaut : un slot ne se rejoue pas a un etat passe
        with self.assertRaises(rv.Invalid): rv.check_record(r)
        r["replay"]["at"] = "latest"; rv.check_record(r)
        for kind in ("utc", "commit", "file"):   # meme au present : un fichier web ou un commit ne se rejoue pas avec ce verificateur
            r2 = rec(["http://a/"], point={"kind": kind, "number": 5}); r2["replay"]["at"] = "latest"
            with self.assertRaises(rv.Invalid): rv.check_record(r2)
    def test_an_empty_or_unreadable_file_is_exit_code_2_never_a_difference_code(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "e.json"); json.dump({"standard": rv.STANDARD, "records": []}, open(f, "w")); self.assertEqual(rv.main([f]), 2)
        g = os.path.join(d, "g.json"); open(g, "w").write("{not json"); self.assertEqual(rv.main([g]), 2); self.assertEqual(rv.main([os.path.join(d, "absent.json")]), 2)
        h = os.path.join(d, "h.json"); json.dump({"standard": rv.STANDARD, "records": [{"id": "x"}]}, open(h, "w")); self.assertEqual(rv.main([h]), 2)
        k = os.path.join(d, "k.json"); json.dump({"standard": rv.STANDARD, "records": ["str"]}, open(k, "w")); self.assertEqual(rv.main([k]), 2)
    def test_an_address_in_base58_is_compared_exactly_and_hex_without_case(self):
        self.assertEqual(rv.norm("AuthKey"), "AuthKey"); self.assertEqual(rv.norm("0xABcd"), "0xabcd"); self.assertEqual(rv.norm("0Xab"), "0xab"); self.assertEqual(rv.norm("Bcwt"), "Bcwt")
    def test_allow_local_nodes_needs_the_environment_variable_too(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "a.json"); json.dump({"standard": rv.STANDARD, "records": [rec(["http://127.0.0.1:9/"])]}, open(f, "w"))
        saved = os.environ.pop("REPLAY_VERIFY_ALLOW_LOCAL", None)
        try: self.assertEqual(rv.main([f, "--allow-local-nodes"]), 2)
        finally:
            if saved is not None: os.environ["REPLAY_VERIFY_ALLOW_LOCAL"] = saved


if __name__ == "__main__":
    unittest.main()
