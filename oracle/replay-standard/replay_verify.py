#!/usr/bin/env python3
"""Verificateur de reference de REPLAY STANDARD v0.1. Une commande, uniquement la bibliotheque standard de Python.

    python3 replay_verify.py FICHIER.json            rejoue chaque enregistrement sur ses noeuds (lecture seule) et rend OK, DIFFERENCE ou UNREAD
    python3 replay_verify.py FICHIER.json --offline  ne touche pas au reseau : controle le format, l'empreinte de la piece brute et que la piece brute dit bien la valeur attendue
    python3 replay_verify.py --self-test             plante une fausse valeur et verifie que le verificateur la voit

Codes de sortie : 0 aucun ecart ; 1 au moins une DIFFERENCE ; 2 fichier invalide ; 3 avec --strict, au moins un UNREAD.
Regles : un enregistrement non lu, perime ou sans noeud qui repond est UNREAD, jamais OK et jamais un zero ; un noeud qui annonce un autre chainId est ecarte ; un seul noeud qui donne une valeur lisible decide seul (OK ou DIFFERENCE) et la ligne porte l'indicateur `un_seul_noeud` ; un noeud compte une fois par hote et port, pas par adresse.
Le script n'emet que les methodes d'une LISTE BLANCHE de lecture (voir ALLOWED_METHODS) et n'interroge, par defaut, que les noeuds d'une LISTE FERMEE (un noeud nomme par l'enregistrement est ignore et dit ; --trust-record-nodes pour interroger les siens : https et hotes publics seulement).
"""
import argparse, collections, datetime, hashlib, ipaddress, json, os, re, socket, sys, threading, time, urllib.parse, urllib.request

STANDARD = "replay-standard/0.1"
# LISTE BLANCHE de methodes de lecture : tout nom qui n'y figure pas exactement est refuse (une methode d'ecriture n'a pas besoin d'etre connue pour etre refusee).
ALLOWED_METHODS = ("eth_call", "eth_getCode", "eth_getStorageAt", "eth_getBlockByNumber", "eth_chainId", "eth_blockNumber", "eth_getLogs",
                   "getAccountInfo", "getMultipleAccounts", "getGenesisHash", "getSlot", "getBlockTime", "getBalance")
MAX_LOG_RANGE = 50000            # blocs d'une fenetre eth_getLogs
MAX_DATA_CHARS = 2 + 2 * 1024    # donnees d'un eth_call : 1024 octets
MAX_RECORD_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
RPC_TIMEOUT = 20
# LISTE FERMEE de noeuds : par defaut un enregistrement ne peut pas nommer un noeud hors de cette liste (le noeud nomme est ignore et dit).
ALLOWED_NODES = frozenset("""https://1rpc.io/sepolia https://998.rpc.thirdweb.com https://api.devnet.solana.com https://api.mainnet-beta.solana.com https://arbitrum-sepolia-rpc.publicnode.com https://arbitrum-sepolia.drpc.org
https://base-sepolia-rpc.publicnode.com https://base-sepolia.drpc.org https://ethereum-sepolia-rpc.publicnode.com https://sepolia.gateway.tenderly.co https://monad-testnet.drpc.org https://rpc.ankr.com/monad_testnet
https://rpc.hyperliquid-testnet.xyz/evm https://rpc.moderato.tempo.xyz https://rpc.testnet.tempo.xyz https://rpc.testnet.chain.robinhood.com https://rpc.testnet.chain.robinhood.com/rpc https://rpc.mainnet.chain.robinhood.com
https://sepolia-rollup.arbitrum.io/rpc https://sepolia.base.org https://testnet-rpc.monad.xyz/ https://testnet-rpc.plasma.to https://ethereum-rpc.publicnode.com https://rpc.mevblocker.io https://mainnet.base.org
https://base-rpc.publicnode.com https://arb1.arbitrum.io/rpc https://arbitrum-one-rpc.publicnode.com https://mainnet.optimism.io https://optimism-rpc.publicnode.com https://bsc-rpc.publicnode.com
https://bsc-dataseed1.bnbchain.org https://polygon-bor-rpc.publicnode.com https://polygon.drpc.org""".split())
DEFAULT_NODES = {1: ["https://ethereum-rpc.publicnode.com", "https://rpc.mevblocker.io"], 8453: ["https://mainnet.base.org", "https://base-rpc.publicnode.com"], 42161: ["https://arb1.arbitrum.io/rpc", "https://arbitrum-one-rpc.publicnode.com"],
                 10: ["https://mainnet.optimism.io", "https://optimism-rpc.publicnode.com"], 56: ["https://bsc-rpc.publicnode.com", "https://bsc-dataseed1.bnbchain.org"], 137: ["https://polygon-bor-rpc.publicnode.com", "https://polygon.drpc.org"],
                 11155111: ["https://ethereum-sepolia-rpc.publicnode.com", "https://sepolia.gateway.tenderly.co"], 84532: ["https://sepolia.base.org", "https://base-sepolia-rpc.publicnode.com"], 421614: ["https://sepolia-rollup.arbitrum.io/rpc", "https://arbitrum-sepolia-rpc.publicnode.com"],
                 998: ["https://rpc.hyperliquid-testnet.xyz/evm", "https://998.rpc.thirdweb.com"], 10143: ["https://testnet-rpc.monad.xyz/", "https://monad-testnet.drpc.org"], 9746: ["https://testnet-rpc.plasma.to"],
                 42431: ["https://rpc.moderato.tempo.xyz", "https://rpc.testnet.tempo.xyz"], 46630: ["https://rpc.testnet.chain.robinhood.com/rpc"], 4663: ["https://rpc.mainnet.chain.robinhood.com"]}
DEFAULT_SOLANA = ["https://api.devnet.solana.com"]
POLICIES = ("closed", "trust", "local-test")   # closed : liste fermee ; trust : les noeuds de l'enregistrement, https et hotes publics seulement ; local-test : tests et auto-test seulement ; depuis la ligne de commande il faut l'option --allow-local-nodes ET la variable d'environnement REPLAY_VERIFY_ALLOW_LOCAL=1
REQUIRED = ("id", "claim", "network", "point", "replay", "expires", "state")


class Invalid(Exception):
    pass


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"))


def parse_utc(s):
    for f in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%MZ"):
        try:
            return datetime.datetime.strptime(s, f).replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            pass
    raise Invalid("date illisible : %r" % s)


def check_record(r):
    """Les six champs du format : reseau et chainId, point nomme, commande de rejeu, peremption, etat lu ou non lu, piece brute."""
    for k in REQUIRED:
        if k not in r:
            raise Invalid("%s : champ absent : %s" % (r.get("id", "?"), k))
    if not isinstance(r.get("id"), str) or not r["id"] or not isinstance(r.get("claim"), str) or not r["claim"]:
        raise Invalid("id et claim sont des chaines non vides")
    n = r["network"]
    if not n.get("name") or not (isinstance(n.get("chainId"), int) or (isinstance(n.get("genesisHash"), str) and n["genesisHash"])):
        raise Invalid("%s : network doit porter name et chainId (entier, reseau EVM) ou genesisHash (Solana)" % r["id"])
    if "genesisBlockHash" in n and not (isinstance(n["genesisBlockHash"], str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", n["genesisBlockHash"]) and isinstance(n.get("chainId"), int)):
        raise Invalid("%s : network.genesisBlockHash : 32 octets en hexadecimal, avec un chainId (reseau EVM)" % r["id"])
    p = r["point"]
    if p.get("kind") not in ("block", "slot"):
        raise Invalid("%s : point.kind vaut block (un bloc EVM) ou slot (Solana : la date de la lecture, pas un etat passe) ; un fichier web ou un commit ne se rejouent pas avec ce verificateur" % r["id"])
    if isinstance(p.get("number"), bool) or not isinstance(p.get("number"), int) or p["number"] < 0:
        raise Invalid("%s : point.number est un entier positif ou nul (le mot latest n'est pas un point nomme)" % r["id"])
    if r["replay"].get("at", "point") == "point" and p["kind"] != "block":
        raise Invalid("%s : un rejeu a un point nomme (at: point) exige point.kind = block ; un slot se lit au present (at: latest)" % r["id"])
    rep = r["replay"]
    if not rep.get("method") or not isinstance(rep.get("params"), list) or not rep.get("nodes"):
        raise Invalid("%s : replay doit porter method, params, nodes" % r["id"])
    if not isinstance(rep["method"], str) or rep["method"] not in ALLOWED_METHODS:
        raise Invalid("%s : methode hors de la liste blanche de lecture : %r" % (r["id"], str(rep["method"])[:40]))
    check_params(r["id"], rep["method"], rep["params"])
    if rep.get("at", "point") == "point":   # un rejeu a un point nomme doit LIRE le point nomme : reseau EVM, commande qui porte BLOCK, aucune etiquette de bloc ecrite en dur
        if not isinstance(n.get("chainId"), int):
            raise Invalid("%s : un rejeu a un point nomme (at: point) exige un reseau EVM (chainId) ; un enregistrement Solana se rejoue au present (at: latest)" % r["id"])
        flat = canon(rep["params"])
        if '"BLOCK"' not in flat:
            raise Invalid("%s : un rejeu a un point nomme (at: point) doit porter le point nomme BLOCK dans sa commande" % r["id"])
        if re.search(r'"(latest|pending|earliest|safe|finalized)"', flat):
            raise Invalid("%s : un rejeu a un point nomme n'ecrit aucune etiquette de bloc (latest, pending, earliest, safe, finalized) dans sa commande" % r["id"])
    if len(canon(r).encode()) > MAX_RECORD_BYTES:
        raise Invalid("%s : enregistrement de plus de %d octets" % (r["id"], MAX_RECORD_BYTES))
    if rep.get("at", "point") not in ("point", "latest"):
        raise Invalid("%s : replay.at vaut point ou latest" % r["id"])
    if "valid_until" not in r["expires"]:
        raise Invalid("%s : expires.valid_until absent" % r["id"])
    parse_utc(r["expires"]["valid_until"])
    st = r["state"]
    if st.get("read") is True:
        if "expected" not in r or "value" not in r["expected"]:
            raise Invalid("%s : un enregistrement lu doit porter expected.value" % r["id"])
        if r["expected"].get("compare", "equal") not in ("equal", "gte", "lte"):
            raise Invalid("%s : expected.compare vaut equal, gte ou lte" % r["id"])
    elif st.get("read") is False:
        if "expected" in r:
            raise Invalid("%s : un enregistrement non lu ne porte AUCUNE valeur attendue (non lu n'est pas zero)" % r["id"])
        if not st.get("cause"):
            raise Invalid("%s : un enregistrement non lu dit pourquoi (state.cause)" % r["id"])
    else:
        raise Invalid("%s : state.read vaut true ou false" % r["id"])


def _hexint(x):
    return int(x, 16) if isinstance(x, str) and re.fullmatch(r"0x[0-9a-fA-F]{1,16}", x) else None


def check_params(rid, method, params):
    """Forme des parametres d'une lecture : bornee, jamais interpretee. Une fenetre de journaux est bornee, un bloc se lit sans ses transactions, des donnees d'appel ont une taille maximale."""
    if method == "eth_getLogs":
        f = params[0] if params and isinstance(params[0], dict) else None
        if not f or set(f) - {"address", "fromBlock", "toBlock", "topics"}:
            raise Invalid("%s : eth_getLogs : un filtre avec address, fromBlock, toBlock, topics seulement" % rid)
        lo, hi = _hexint(f.get("fromBlock")), (f.get("toBlock") if f.get("toBlock") == "BLOCK" else _hexint(f.get("toBlock")))
        if lo is None or hi is None:
            raise Invalid("%s : eth_getLogs : fromBlock et toBlock doivent etre des blocs (toBlock peut etre le point nomme BLOCK)" % rid)
        if hi != "BLOCK" and not (0 <= hi - lo <= MAX_LOG_RANGE):
            raise Invalid("%s : eth_getLogs : fenetre de plus de %d blocs" % (rid, MAX_LOG_RANGE))
    elif method == "eth_getBlockByNumber":
        if len(params) != 2 or params[1] is not False:
            raise Invalid("%s : eth_getBlockByNumber : l'en-tete seulement (second parametre false)" % rid)
    elif method == "eth_call":
        c = params[0] if params and isinstance(params[0], dict) else None
        if not c or set(c) - {"to", "data"} or not isinstance(c.get("data", "0x"), str) or len(c.get("data", "0x")) > MAX_DATA_CHARS:
            raise Invalid("%s : eth_call : to et data seulement, donnees de %d octets au plus" % (rid, (MAX_DATA_CHARS - 2) // 2))


def raw_digest(responses):
    return hashlib.sha256(canon(responses).encode()).hexdigest()


def pick(value, path):
    for k in path:
        value = value[k] if isinstance(value, dict) else value[int(k)]
    return value


def norm(v):
    """equal est EXACT, sauf pour un mot hexadecimal 0x... (comparaison sans casse : une adresse EVM s'ecrit en majuscules ou en minuscules). Une adresse Solana (base58) garde sa casse."""
    return v.lower() if isinstance(v, str) and re.fullmatch(r"0[xX][0-9a-fA-F]*", v) else v


def number(v):
    """Un entier lu comme tel : un mot hexadecimal 0x..., un entier, ou une chaine decimale."""
    if isinstance(v, bool):
        raise ValueError("booleen")
    if isinstance(v, int):
        return v
    return int(v, 16) if str(v).lower().startswith("0x") else int(v)


def holds(got, want, how):
    """equal : egalite ; gte : got >= want (un plancher : delai minimal, nombre minimal de signataires) ; lte : got <= want (un plafond)."""
    if how == "equal":
        return got == want
    g, w = number(got), number(want)
    return g >= w if how == "gte" else g <= w


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None   # un noeud qui redirige est un noeud muet, la redirection n'est jamais suivie


def rpc(url, method, params, timeout=RPC_TIMEOUT):
    """Un appel de lecture. Methode relue dans la liste blanche a l'appel ; pas de redirection, pas de proxy ; reponse bornee."""
    if method not in ALLOWED_METHODS:
        raise ValueError("method outside the read-only whitelist")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"content-type": "application/json", "user-agent": "replay-verify/0.1"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open(req, timeout=timeout) as r:
        raw = r.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("response larger than %d bytes" % MAX_RESPONSE_BYTES)
    return json.loads(raw)


def host_is_public(url):
    """Politique trust : https, un nom d'hote, et AUCUNE adresse privee, de bouclage, locale au lien, reservee ou multicast (resolution faite ici)."""
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or not u.hostname:
        return False
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, ValueError):   # un port hors de la plage donne ValueError : l'adresse est ignoree, le fichier n'est pas declare illisible
        return False
    for i in infos:
        ip = ipaddress.ip_address(i[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return bool(infos)


def _node_key(u):
    """La cle d'un noeud : (hote, port), l'hote en minuscules et sans point final, le port par defaut du schema quand il n'est pas ecrit ; un « user@ » n'y entre pas. Deux adresses de meme cle sont le meme noeud. Une adresse sans hote lisible est sa propre cle."""
    p = urllib.parse.urlparse(u)
    try:
        port = p.port or {"https": 443, "http": 80}.get(p.scheme)
    except ValueError:
        return u
    host = (p.hostname or "").rstrip(".").lower()
    return (host, port) if host else u


def _distinct(urls):
    """Un noeud compte une fois : deux adresses de meme hote et meme port (ecrites :443, user@ ou point final compris) sont le meme noeud, une adresse nommee deux fois aussi. Seule la PREMIERE adresse d'un noeud est interrogee. Sinon un seul noeud passerait pour deux et l'indicateur « un seul noeud » disparaitrait."""
    seen, out = set(), []
    for u in urls:
        k = _node_key(u)
        if k not in seen:
            seen.add(k); out.append(u)
    return out


def select_nodes(r, policy):
    """-> (noeuds a interroger, noeuds de l'enregistrement ignores). Par defaut (closed) l'enregistrement ne choisit pas ses noeuds : seuls ceux de la liste fermee sont gardes, sinon ceux de la liste par defaut du reseau."""
    wanted = list(r["replay"]["nodes"])
    if policy == "local-test":
        return _distinct(wanted), []
    if policy == "trust":
        ok = [u for u in wanted if host_is_public(u)]
        return _distinct(ok), [u for u in wanted if u not in ok]
    if policy != "closed":
        raise ValueError("unknown node policy")
    ok = [u for u in wanted if u in ALLOWED_NODES]
    if not ok:
        ok = list(DEFAULT_SOLANA) if "genesisHash" in r["network"] else list(DEFAULT_NODES.get(r["network"].get("chainId"), []))
    return _distinct(ok), [u for u in wanted if u not in ALLOWED_NODES]


def block_hex(n):
    return hex(int(n))


def replay_one(r, now, policy="closed"):
    """Retourne (verdict, details)."""
    if r["state"]["read"] is False:
        return "UNREAD", {"cause": r["state"]["cause"]}
    if now > parse_utc(r["expires"]["valid_until"]):
        return "UNREAD", {"cause": "expired", "valid_until": r["expires"]["valid_until"]}
    rep = r["replay"]; want = norm(r["expected"]["value"]); at = rep.get("at", "point"); how = r["expected"].get("compare", "equal")
    params = json.loads(canon(rep["params"]).replace('"BLOCK"', json.dumps(block_hex(r["point"]["number"]) if at == "point" and r["point"]["kind"] == "block" else "latest")))
    urls, ignored = select_nodes(r, policy)
    if rep["method"] == "eth_getLogs":
        f = params[0]; lo, hi = _hexint(f.get("fromBlock")), _hexint(f.get("toBlock"))
        if lo is None or hi is None or not (0 <= hi - lo <= MAX_LOG_RANGE):
            return "UNREAD", {"cause": "the log window is not bounded to %d blocks at this point" % MAX_LOG_RANGE}
    if not urls:
        return "UNREAD", {"cause": "no node of the closed list serves this network", "ignored_nodes": ignored}
    nodes = []
    for url in urls:
        d = {"node": url}
        try:
            if "genesisHash" in r["network"]:
                idn = rpc(url, "getGenesisHash", [])
                same = idn.get("result") == r["network"]["genesisHash"]
            else:
                idn = rpc(url, "eth_chainId", [])
                same = "result" in idn and int(idn["result"], 16) == r["network"]["chainId"]
                if same and r["network"].get("genesisBlockHash"):   # un chainId n'est pas unique (999 est a la fois HyperEVM et un testnet Wanchain) : le bloc 0 nomme le reseau
                    g = rpc(url, "eth_getBlockByNumber", ["0x0", False]).get("result")
                    same = isinstance(g, dict) and norm(g.get("hash")) == norm(r["network"]["genesisBlockHash"])
                    if not same:
                        d["unusable"] = "wrong_genesis"; nodes.append(d); continue
            if not same:
                d["unusable"] = "wrong_chainId"; nodes.append(d); continue
            ans = rpc(url, rep["method"], params)
            if "error" in ans or "result" not in ans:
                d["unusable"] = "error: %s" % str(ans.get("error"))[:80]; nodes.append(d); continue   # une erreur de noeud est une absence
            try:
                got = norm(pick(ans["result"], rep.get("select", [])))
                if got is None or (got == "0x" and rep["method"] != "eth_getCode"):   # 0x est une VALEUR pour eth_getCode (pas de code), une reponse vide pour tout le reste
                    raise ValueError("empty answer")
                d["value"] = got; d["equal"] = holds(got, want, how)
            except Exception:   # noqa: BLE001 -- le noeud a REPONDU, mais la reponse n'a pas la forme lisible : ce n'est pas une absence, c'est un desaccord de forme
                d.pop("value", None); d["bad_form"] = "the node answered in a form that cannot be read: %s" % str(ans.get("result"))[:60]
        except Exception as e:
            d["unusable"] = "%s: %s" % (type(e).__name__, str(e)[:60])
        nodes.append(d)
    usable = [d for d in nodes if "value" in d]
    flags = ["noeud_de_l_enregistrement_ignore"] if ignored else []
    if any("bad_form" in d for d in nodes):
        return "UNREAD", {"cause": "a node answered in a form that cannot be read (a disagreement of form, not a value)", "nodes": nodes}
    if not usable:
        return "UNREAD", {"cause": "no node answered", "nodes": nodes}
    held = [d["equal"] for d in usable]
    if not all(held) and any(held):
        return "UNREAD", {"cause": "the nodes disagree: one holds the expected value, another does not", "nodes": nodes}
    if len(usable) == 1:   # un seul noeud a donne une valeur lisible : lui seul decide, pour une DIFFERENCE comme pour un OK ; la ligne le dit
        flags.append("un_seul_noeud")
    if not any(held):
        return "DIFFERENCE", {"expected": want, "nodes": nodes, "flags": flags + (["current_value_moved_since_the_point"] if at == "latest" else [])}
    return "OK", {"nodes": nodes, "flags": flags}


def verify_offline(r, now=None):
    """Controle sans reseau : la piece brute existe, son empreinte est la bonne, et chaque reponse brute dit la valeur attendue. Il prouve que le record est COHERENT avec lui-meme, rien de plus : pas qu'un noeud ait jamais donne ces reponses.
    La peremption s'applique comme en ligne. Memes regles de desaccord qu'en ligne : une forme illisible ou un melange rend UNREAD."""
    if r["state"]["read"] is False:
        return "UNREAD", {"cause": r["state"]["cause"]}
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if now > parse_utc(r["expires"]["valid_until"]):
        return "UNREAD", {"cause": "expired", "valid_until": r["expires"]["valid_until"]}
    raw = r.get("raw")
    if not raw or "responses" not in raw or "sha256" not in raw:
        return "UNREAD", {"cause": "no raw evidence in the record"}
    if raw_digest(raw["responses"]) != raw["sha256"]:
        return "DIFFERENCE", {"cause": "raw evidence does not match its sha256"}
    want = norm(r["expected"]["value"]); vals = []; hosts = set(); unusable = []; how = r["expected"].get("compare", "equal")
    for url, body in raw["responses"].items():
        if isinstance(body, str) and body.startswith("ERROR: "):   # un noeud qui n'a pas repondu : garde dans la piece avec son erreur, il ne compte pas
            unusable.append(url); continue
        try:
            ans = json.loads(body)
        except Exception:   # comme en ligne (rpc() leve, le noeud est une absence) : un corps qui n'est pas du JSON ne contredit rien et ne compte pas
            unusable.append(url); continue
        if not isinstance(ans, dict) or "error" in ans or "result" not in ans:   # comme en ligne : un JSON qui n'est pas un objet, une reponse d'erreur, ou « result » ET « error » ensemble : une absence, qui ne contredit rien
            unusable.append(url); continue
        try:
            v = norm(pick(ans["result"], r["replay"].get("select", [])))
            if v is None or (v == "0x" and r["replay"]["method"] != "eth_getCode"):
                raise ValueError("empty answer")
            vals.append(v); hosts.add(_node_key(url))
        except Exception:   # noqa: BLE001
            return "UNREAD", {"cause": "a node answered in a form that cannot be read: %s" % url}
    if not vals:
        return "UNREAD", {"cause": "no usable raw answer", "unusable": unusable}
    try:
        held = [holds(v, want, how) for v in vals]
    except (ValueError, TypeError):
        return "UNREAD", {"cause": "a raw value cannot be compared as a number"}
    if not all(held) and any(held):
        return "UNREAD", {"cause": "the raw answers disagree: one holds the expected value, another does not"}
    one = ["un_seul_noeud"] if len(hosts) == 1 else []   # comme en ligne : un noeud compte une fois par hote et port
    if not any(held):
        return "DIFFERENCE", {"expected": want, "raw_values": vals, "flags": one}
    return "OK", {"raw_values": vals, "flags": one}


def run(path, offline=False, now=None, out=sys.stdout, policy="closed"):
    doc = json.load(open(path)) if isinstance(path, str) else path
    if not isinstance(doc, dict) or doc.get("standard") != STANDARD:
        raise Invalid("standard attendu : " + STANDARD)
    if not isinstance(doc.get("records"), list) or not doc["records"]:
        raise Invalid("records : une liste non vide d'enregistrements (un fichier vide n'affirme rien et ne passe pas au vert)")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    ids = [r.get("id") for r in doc["records"] if isinstance(r, dict)]
    dup = sorted((i for i, c in collections.Counter(ids).items() if c > 1), key=str)
    if dup:
        raise Invalid("identifiants en double : %s (un identifiant nomme un seul enregistrement)" % ", ".join(str(i) for i in dup[:5]))
    results = []
    for r in doc["records"]:
        if not isinstance(r, dict):
            raise Invalid("un enregistrement doit etre un objet")
        check_record(r)
        v, d = (verify_offline(r, now) if offline else replay_one(r, now, policy))
        results.append((r["id"], v, d, r["claim"]))
    cnt = {k: sum(1 for x in results if x[1] == k) for k in ("OK", "DIFFERENCE", "UNREAD")}
    one = sum(1 for x in results if x[1] == "OK" and "un_seul_noeud" in (x[2].get("flags") or []))
    one_d = sum(1 for x in results if x[1] == "DIFFERENCE" and "un_seul_noeud" in (x[2].get("flags") or []))
    for i, v, d, c in results:
        flags = (d.get("flags") or []) if v in ("OK", "DIFFERENCE") else []
        print("%-6s %-10s %s%s" % (i, v, c[:90], ("   [" + ", ".join(flags) + "]") if flags else ""), file=out)
        if v != "OK":
            print("       ", json.dumps(d)[:300], file=out)
    print("OK %d, DIFFERENCE %d, UNREAD %d (un UNREAD n'est ni un OK ni un zero)%s" % (cnt["OK"], cnt["DIFFERENCE"], cnt["UNREAD"], ("; dont %d OK sur un seul noeud" % one) if one else "") + (("; dont %d DIFFERENCE sur un seul noeud (un seul noeud a donne une valeur lisible : la DIFFERENCE est sa parole seule)" % one_d) if one_d else ""), file=out)
    return results, cnt


def self_test():
    """Lance un faux noeud local, rejoue un enregistrement juste (doit rendre OK), un enregistrement a fausse valeur plantee (doit rendre DIFFERENCE), un noeud muet (doit rendre UNREAD)."""
    import http.server

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            res = {"eth_chainId": "0x1", "eth_call": "0x" + "00" * 31 + "07"}.get(b["method"])
            out = json.dumps({"jsonrpc": "2.0", "id": b["id"], "result": res}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    srv = http.server.HTTPServer(("127.0.0.1", 0), H); th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
    url = "http://127.0.0.1:%d/" % srv.server_address[1]

    def rec(i, value, node=url):
        return {"id": i, "claim": "a value read at a named block", "network": {"name": "self-test", "chainId": 1}, "point": {"kind": "block", "number": 5},
                "replay": {"method": "eth_call", "params": [{"to": "0x" + "11" * 20, "data": "0x"}, "BLOCK"], "nodes": [node]}, "expires": {"valid_until": "2099-01-01T00:00Z"},
                "state": {"read": True}, "expected": {"value": value}}
    good = "0x" + "00" * 31 + "07"; planted = "0x" + "00" * 31 + "08"
    doc = {"standard": STANDARD, "records": [rec("good", good), rec("planted", planted), rec("mute", good, "http://127.0.0.1:9/")]}
    import io
    res, cnt = run(doc, out=io.StringIO(), policy="local-test")
    srv.shutdown(); srv.server_close()
    got = {i: v for i, v, _, _ in res}
    ok = got == {"good": "OK", "planted": "DIFFERENCE", "mute": "UNREAD"}
    print("auto-test : juste=%s, fausse valeur plantee=%s, noeud muet=%s -> %s" % (got["good"], got["planted"], got["mute"], "OK" if ok else "ECHEC"))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0]); ap.add_argument("file", nargs="?"); ap.add_argument("--offline", action="store_true"); ap.add_argument("--strict", action="store_true"); ap.add_argument("--allow-local-nodes", action="store_true", help="TESTS SEULEMENT : interroger les noeuds locaux de l'enregistrement (faux noeuds) ; ne jamais l'activer sur des enregistrements venus d'ailleurs"); ap.add_argument("--trust-record-nodes", action="store_true", help="interroger les noeuds nommes par l'enregistrement (https, hotes publics seulement) au lieu de la liste fermee"); ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.file:
        ap.error("un fichier est requis")
    if a.allow_local_nodes and os.environ.get("REPLAY_VERIFY_ALLOW_LOCAL") != "1":
        print("--allow-local-nodes est reserve aux tests : il faut aussi REPLAY_VERIFY_ALLOW_LOCAL=1 dans l'environnement", file=sys.stderr); return 2
    try:
        _, cnt = run(a.file, offline=a.offline, policy="local-test" if a.allow_local_nodes else ("trust" if a.trust_record_nodes else "closed"))
    except Invalid as e:
        print("FICHIER INVALIDE :", e, file=sys.stderr); return 2
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as e:   # JSON illisible, fichier absent, structure inattendue : jamais le code d'une DIFFERENCE
        print("FICHIER ILLISIBLE OU MAL FORME :", type(e).__name__, str(e)[:100], file=sys.stderr); return 2
    return 1 if cnt["DIFFERENCE"] else (3 if a.strict and cnt["UNREAD"] else 0)


if __name__ == "__main__":
    sys.exit(main())
