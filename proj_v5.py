import networkx as nx
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.lines import Line2D
from matplotlib.colors import to_rgba
from collections import deque
import requests, time, datetime

# ══════════════════════════════════════════════════════════════════════
# KNOWN ADDRESS DATABASE
# ══════════════════════════════════════════════════════════════════════
KNOWN_ADDRESSES = {
    # Tornado Cash (OFAC sanctioned)
    "0xd90e2f925da726b50c4ed8d0fb90ad053324f31d": ("Tornado Cash Router",   "mixer",    "OFAC sanctioned"),
    "0x910cbd523d972eb0a6f4cae4618ad62622b39dbf": ("Tornado Cash 10 ETH",   "mixer",    "OFAC sanctioned"),
    "0xa160cdab225685da1d56aa342ad8841c3b53f291": ("Tornado Cash 100 ETH",  "mixer",    "OFAC sanctioned"),
    "0x47ce0c6ef4b686c5c84d23c04e6c35fcb62b7af5":("Tornado Cash 1 ETH",    "mixer",    "OFAC sanctioned"),
    "0x12d66f87a04a9e220c9d5078bb90b13a71e5fbc" :("Tornado Cash 0.1 ETH",  "mixer",    "OFAC sanctioned"),
    "0xfd8610d20aa15b7b2e3be39b396a1bc3516c7144": ("Tornado Cash 1 ETH(2)", "mixer",    "OFAC sanctioned"),
    # Exchanges
    "0x28c6c06298d514db089934071355e5743bf21d60": ("Binance Hot Wallet 1",  "exchange", "Binance"),
    "0x21a31ee1afc51d94c2efccaa2092ad1028285549": ("Binance Hot Wallet 2",  "exchange", "Binance"),
    "0xfe9e8709d3215310075d67e3ed32a380ccf451c8": ("Coinbase Hot Wallet",   "exchange", "Coinbase"),
    "0xa9d1e08c7793af67e9d92fe308d5697fb81d3e43": ("Coinbase 2",            "exchange", "Coinbase"),
    "0x3cd751e6b0078be393132286c442345e5dc49699": ("Kraken Hot Wallet",     "exchange", "Kraken"),
    "0xda9dfa130df4de4673b89022ee50ff26f6ea73cf": ("Kraken 2",              "exchange", "Kraken"),
    "0x267be1c1d684f78cb4f6a176c4911b741e4ffdc0": ("Huobi Hot Wallet",      "exchange", "Huobi"),
    "0x6748f50f686bfbca6fe8ad62b22228b87f31ff2b": ("OKX Hot Wallet",        "exchange", "OKX"),
    # Bridges
    "0x40ec5b33f54e0e8a33a975908c5ba1c14e5bbbdf": ("Polygon PoS Bridge",   "bridge",   "ETH→Polygon"),
    "0x99c9fc46f92e8a1c0dec1b1747d010903e884be1": ("Optimism Bridge",       "bridge",   "ETH→Optimism"),
    "0x4dbd4fc535ac27206064b68ffcf827b0a60bab3f": ("Arbitrum Inbox",        "bridge",   "ETH→Arbitrum"),
    "0x3154cf16ccdb4c6d922629664174b904d80f2c35": ("BSC Token Hub",         "bridge",   "ETH→BSC"),
    # DEX
    "0x7a250d5630b4cf539739df2c5dacb4c659f2488d": ("Uniswap V2 Router",    "contract", "DEX"),
    "0x68b3465833fb72a70ecdf485e0e4c7bd8665fc45": ("Uniswap V3 Router",    "contract", "DEX"),
    "0x1111111254fb6c44bac0bed2854e76f90643097d": ("1inch Router v3",      "contract", "DEX aggregator"),
}
KNOWN_ADDRESSES = {k.lower(): v for k, v in KNOWN_ADDRESSES.items()}

def lookup_address(addr):
    return KNOWN_ADDRESSES.get(addr.lower(), None)

# ══════════════════════════════════════════════════════════════════════
# SERIAL NUMBER REGISTRY
# ══════════════════════════════════════════════════════════════════════
class SerialRegistry:
    def __init__(self, seed_address):
        self._map   = {}
        self._count = 0
        self.register(seed_address, force_label="W-000")

    def register(self, addr, force_label=None):
        key = addr.lower()
        if key not in self._map:
            if force_label:
                self._map[key] = force_label
            else:
                self._count += 1
                self._map[key] = f"W-{self._count:03d}"
        return self._map[key]

    def get(self, addr):
        return self._map.get(addr.lower(), addr[:8] + "…")

# ══════════════════════════════════════════════════════════════════════
# ETHERSCAN FETCH HELPERS
# ══════════════════════════════════════════════════════════════════════
BASE_URL = "https://api.etherscan.io/v2/api"

def _paginate(address, action, api_key, max_txs=200):
    collected, page, page_size, truncated = [], 1, 100, False
    while len(collected) < max_txs:
        params = {
            "chainid": 1, "module": "account", "action": action,
            "address": address, "startblock": 0, "endblock": 99_999_999,
            "page": page, "offset": page_size, "sort": "asc",
            "apikey": api_key,
        }
        try:
            data = requests.get(BASE_URL, params=params, timeout=12).json()
        except Exception as e:
            print(f"    [!] {action} error: {e}")
            break
        if data.get("status") != "1":
            break
        results = data["result"]
        collected.extend(results)
        if len(collected) >= max_txs:
            truncated = True
            break
        if len(results) < page_size:
            break
        page += 1
        time.sleep(0.22)
    return collected[:max_txs], truncated

def _get_normal_eth(address, api_key, max_txs):
    raw, trunc = _paginate(address, "txlist", api_key, max_txs)
    out = []
    for tx in raw:
        if tx["from"].lower() != address.lower(): continue
        if not tx.get("to", ""): continue
        out.append({
            "hash": tx["hash"], "from": tx["from"], "to": tx["to"],
            "value_eth": int(tx["value"]) / 1e18, "value_token": None,
            "token_symbol": "ETH", "token_contract": None,
            "blockNumber": tx["blockNumber"], "timeStamp": tx["timeStamp"],
            "gas": tx["gas"], "gasPrice": tx["gasPrice"],
            "isError": tx["isError"], "tx_type": "normal",
        })
    return out, trunc

def _get_internal(address, api_key, max_txs):
    raw, trunc = _paginate(address, "txlistinternal", api_key, max_txs)
    out = []
    for tx in raw:
        if tx.get("from", "").lower() != address.lower(): continue
        if not tx.get("to", ""): continue
        if int(tx.get("value", "0")) == 0: continue
        if tx.get("isError", "0") == "1": continue
        out.append({
            "hash": tx["hash"], "from": tx["from"], "to": tx["to"],
            "value_eth": int(tx["value"]) / 1e18, "value_token": None,
            "token_symbol": "ETH(int)", "token_contract": None,
            "blockNumber": tx["blockNumber"], "timeStamp": tx["timeStamp"],
            "gas": tx.get("gas", "0"), "gasPrice": tx.get("gasPrice", "0"),
            "isError": tx.get("isError", "0"), "tx_type": "internal",
        })
    return out, trunc

def _get_erc20(address, api_key, max_txs):
    raw, trunc = _paginate(address, "tokentx", api_key, max_txs)
    out = []
    for tx in raw:
        if tx.get("from", "").lower() != address.lower(): continue
        if not tx.get("to", ""): continue
        dec = int(tx.get("tokenDecimal", "18") or "18")
        amt = int(tx.get("value", "0")) / (10 ** dec)
        out.append({
            "hash": tx["hash"], "from": tx["from"], "to": tx["to"],
            "value_eth": 0.0, "value_token": amt,
            "token_symbol": tx.get("tokenSymbol", "???"),
            "token_contract": tx.get("contractAddress", ""),
            "blockNumber": tx["blockNumber"], "timeStamp": tx["timeStamp"],
            "gas": tx.get("gas", "0"), "gasPrice": tx.get("gasPrice", "0"),
            "isError": "0", "tx_type": "erc20",
        })
    return out, trunc

def get_all_outgoing(address, api_key, max_txs=200):
    eth,  t1 = _get_normal_eth(address, api_key, max_txs)
    intr, t2 = _get_internal(address, api_key, max_txs)
    erc,  t3 = _get_erc20(address, api_key, max_txs)
    time.sleep(0.25)
    return (eth + intr + erc), (t1 or t2 or t3), {
        "normal": len(eth), "internal": len(intr), "erc20": len(erc)
    }

# ══════════════════════════════════════════════════════════════════════
# BFS TRAVERSAL
# ══════════════════════════════════════════════════════════════════════
def trace_transactions(start_address, api_key,
                       max_depth=2, max_txs_per_wallet=200):
    reg         = SerialRegistry(start_address)
    G           = nx.MultiDiGraph()
    queue       = deque([(start_address, 0)])
    visited     = {start_address.lower()}
    node_meta   = {}
    edge_list   = []
    depth_counts= {}

    node_meta[start_address.lower()] = {
        "serial": "W-000", "depth": 0, "label": "Seed Wallet",
        "category": None, "note": None, "truncated": False,
        "recv_eth": 0.0, "sent_eth": 0.0,
        "recv_tokens": {}, "sent_tokens": {},
    }

    print("\n" + "═" * 65)
    print("  TRACING SPLINTERED CRYPTOCURRENCY TRANSACTIONS  v4.0")
    print("═" * 65)
    print(f"  Seed  : {start_address}")
    print(f"  Depth : {max_depth}   |   Max txs/wallet: {max_txs_per_wallet}")
    print("═" * 65 + "\n")

    while queue:
        address, depth = queue.popleft()
        if depth >= max_depth:
            continue

        serial = reg.get(address)
        depth_counts[depth] = depth_counts.get(depth, 0) + 1
        print(f"  [{serial}]  depth={depth}  {address[:16]}…  (queue:{len(queue)})")

        txs, truncated, type_cnts = get_all_outgoing(
            address, api_key, max_txs=max_txs_per_wallet)

        meta = node_meta.setdefault(address.lower(), {
            "serial": serial, "depth": depth, "label": None,
            "category": None, "note": None, "truncated": False,
            "recv_eth": 0.0, "sent_eth": 0.0,
            "recv_tokens": {}, "sent_tokens": {},
        })
        meta["truncated"] = truncated

        if truncated:
            print(f"    ⚠  TRUNCATED at {serial} — raise max_txs")
        if not txs:
            print(f"    → No outgoing txs")
            continue

        print(f"    → ETH:{type_cnts['normal']}  "
              f"Internal:{type_cnts['internal']}  "
              f"ERC-20:{type_cnts['erc20']}")

        for tx in txs:
            recipient  = tx["to"]
            rec_lower  = recipient.lower()
            rec_serial = reg.register(recipient)

            known = lookup_address(recipient)
            label, category, note = known if known else (None, None, None)

            if known and rec_lower not in node_meta:
                flag = {"mixer": "🚨 MIXER", "bridge": "🌉 BRIDGE",
                        "exchange": "🏦 EXCHANGE"}.get(category, "")
                print(f"    {flag}  {rec_serial} = {label}  [{note}]")

            rn = node_meta.setdefault(rec_lower, {
                "serial": rec_serial, "depth": depth + 1,
                "label": label, "category": category, "note": note,
                "truncated": False,
                "recv_eth": 0.0, "sent_eth": 0.0,
                "recv_tokens": {}, "sent_tokens": {},
            })
            rn["label"]    = rn["label"]    or label
            rn["category"] = rn["category"] or category
            rn["note"]     = rn["note"]     or note

            meta["sent_eth"] += tx["value_eth"]
            rn["recv_eth"]   += tx["value_eth"]
            if tx["tx_type"] == "erc20" and tx["value_token"]:
                sym = tx["token_symbol"]
                meta["sent_tokens"][sym] = meta["sent_tokens"].get(sym, 0) + tx["value_token"]
                rn["recv_tokens"][sym]   = rn["recv_tokens"].get(sym, 0)   + tx["value_token"]

            G.add_edge(
                address, recipient,
                value_eth=tx["value_eth"], value_token=tx["value_token"],
                token_symbol=tx["token_symbol"], tx_hash=tx["hash"],
                block=tx["blockNumber"], timestamp=tx["timeStamp"],
                gas=tx["gas"], gas_price=tx["gasPrice"],
                is_error=tx["isError"], tx_type=tx["tx_type"],
                depth=depth, from_serial=serial, to_serial=rec_serial,
            )
            edge_list.append({
                "from_serial": serial, "to_serial": rec_serial,
                "from_addr": address, "to_addr": recipient,
                "value_eth": tx["value_eth"], "value_token": tx["value_token"],
                "token_symbol": tx["token_symbol"], "tx_type": tx["tx_type"],
                "tx_hash": tx["hash"], "block": tx["blockNumber"],
                "timestamp": tx["timeStamp"],
            })

            if rec_lower not in visited:
                visited.add(rec_lower)
                if category not in ("mixer", "exchange"):
                    queue.append((recipient, depth + 1))
                else:
                    print(f"    → Not traversing into {category}: {label}")

    print("\n" + "═" * 65)
    print("  TRAVERSAL COMPLETE")
    print("─" * 65)
    for d, c in sorted(depth_counts.items()):
        print(f"  Depth {d}: {c} wallets processed")
    print(f"  Total: {G.number_of_nodes()} wallets  |  "
          f"{G.number_of_edges()} transactions")
    print("═" * 65 + "\n")

    return G, node_meta, reg, edge_list

# ══════════════════════════════════════════════════════════════════════
# STATISTICS
# ══════════════════════════════════════════════════════════════════════
def compute_stats(G, start_address, node_meta):
    total_eth = seed_eth = 0.0
    token_totals, depth_splits = {}, {}
    type_splits = {"normal": 0, "internal": 0, "erc20": 0}
    for u, v, d in G.edges(data=True):
        dep   = d.get("depth", 0)
        ttype = d.get("tx_type", "normal")
        veth  = d.get("value_eth", 0.0)
        vtok  = d.get("value_token")
        sym   = d.get("token_symbol", "ETH")
        depth_splits[dep] = depth_splits.get(dep, 0) + 1
        type_splits[ttype] = type_splits.get(ttype, 0) + 1
        if ttype in ("normal", "internal"):
            total_eth += veth
            if u.lower() == start_address.lower():
                seed_eth += veth
        elif ttype == "erc20" and vtok:
            token_totals[sym] = token_totals.get(sym, 0) + vtok
    return {
        "direct_splinters": G.out_degree(start_address),
        "all_wallets":      G.number_of_nodes() - 1,
        "total_txs":        G.number_of_edges(),
        "seed_eth":         seed_eth,
        "total_eth":        total_eth,
        "token_totals":     token_totals,
        "depth_splits":     depth_splits,
        "type_splits":      type_splits,
        "mixer_hits":   sum(1 for m in node_meta.values() if m.get("category") == "mixer"),
        "bridge_hits":  sum(1 for m in node_meta.values() if m.get("category") == "bridge"),
        "exchange_hits":sum(1 for m in node_meta.values() if m.get("category") == "exchange"),
        "truncated_cnt":sum(1 for m in node_meta.values() if m.get("truncated")),
    }

# ══════════════════════════════════════════════════════════════════════
# COLOUR HELPERS
# ══════════════════════════════════════════════════════════════════════
CAT_COLOR   = {"mixer":    "#E53935", "bridge":  "#1565C0",
               "exchange": "#2E7D32", "contract":"#F57F17"}
DEPTH_COLOR = {0: "#FF5722", 1: "#64B5F6", 2: "#81C784", 3: "#FFD54F"}
HIGHLIGHT   = "#FFD700"          # bright yellow for chain highlight
DIM_ALPHA   = 0.12               # opacity for non-chain elements when dimmed

def _node_base_color(addr, node_meta, start_address):
    meta = node_meta.get(addr.lower(), {})
    cat  = meta.get("category")
    dep  = meta.get("depth", 1)
    if addr.lower() == start_address.lower():
        return "#FF5722"
    return CAT_COLOR.get(cat) if cat else DEPTH_COLOR.get(dep, "#B0BEC5")

def _dim(color_hex, alpha=DIM_ALPHA):
    """Return a dimmed RGBA tuple from a hex colour."""
    r, g, b, _ = to_rgba(color_hex)
    return (r, g, b, alpha)

# ══════════════════════════════════════════════════════════════════════
# [NEW]  CHAIN COMPUTATION
# Given a clicked node, find all ancestors + descendants in the graph
# (for a MultiDiGraph we use the underlying DiGraph for path queries)
# ══════════════════════════════════════════════════════════════════════
def get_full_chain(G, clicked_node):
    """
    Returns (chain_nodes set, chain_edges set, path_strings list).
    chain_nodes  : all nodes that are ancestors or descendants of clicked_node
                   including clicked_node itself.
    chain_edges  : set of (u, v) tuples that connect chain nodes.
    path_strings : readable hop descriptions for the panel.
    """
    # Work on a simple DiGraph for reachability (ignores parallel edges)
    SG = nx.DiGraph(G)

    ancestors   = nx.ancestors(SG, clicked_node)
    descendants = nx.descendants(SG, clicked_node)
    chain_nodes = ancestors | descendants | {clicked_node}

    # All edges between chain nodes (including internal ones)
    chain_edges = set()
    for u, v, d in G.edges(data=True):
        if u in chain_nodes and v in chain_nodes:
            chain_edges.add((u, v))

    # Build readable path strings
    # Walk from every root ancestor through clicked_node to every leaf
    path_strings = []
    roots = [n for n in ancestors if SG.in_degree(n) == 0 or
             all(p not in chain_nodes for p in SG.predecessors(n))]
    if not roots:
        roots = [clicked_node]

    for root in roots:
        try:
            paths = list(nx.all_simple_paths(SG, root, clicked_node, cutoff=6))
            for path in paths[:3]:      # max 3 root→clicked paths shown
                path_strings.append(" → ".join(path))
        except Exception:
            pass

    leaves = [n for n in descendants if SG.out_degree(n) == 0 or
              all(s not in chain_nodes for s in SG.successors(n))]
    for leaf in leaves[:4]:             # max 4 clicked→leaf paths shown
        try:
            paths = list(nx.all_simple_paths(SG, clicked_node, leaf, cutoff=6))
            for path in paths[:2]:
                path_strings.append(" → ".join(path))
        except Exception:
            pass

    return chain_nodes, chain_edges, path_strings

# ══════════════════════════════════════════════════════════════════════
# [NEW-1 + NEW-2]  INTERACTIVE CLICK HANDLER  v4.0
# ══════════════════════════════════════════════════════════════════════
class ChainClickHandler:
    """
    On left-click:
      1. Identify clicked node.
      2. Compute full ancestor+descendant chain.
      3. Redraw graph:
         - Dim all non-chain nodes + edges to near-invisible.
         - Enlarge and brighten chain nodes.
         - Draw chain edges in bright yellow.
         - Draw internal edges (hidden normally) ONLY for chain nodes,
           in dashed orange.
         - Show two info panels: node metadata + chain path.
    On right-click or clicking empty space:
      - Reset graph to default state.
    """

    def __init__(self, fig, ax, G, pos, node_meta, reg, start_address, stats):
        self.fig          = fig
        self.ax           = ax
        self.G            = G
        self.pos          = pos
        self.node_meta    = node_meta
        self.reg          = reg
        self.start_address= start_address
        self.stats        = stats

        # ── Artist handles kept for clean redraw ──────────────────────
        # Base layer artists (drawn once at init, modified on click)
        self._base_nodes  = None   # PathCollection
        self._base_labels = {}     # dict of text artists
        self._base_edges_normal = []
        self._base_edges_erc20  = []
        # Overlay artists (created on click, removed on reset)
        self._overlays    = []
        # Annotation panels
        self._panels      = []
        # Current state
        self._active_node = None

        fig.canvas.mpl_connect("button_press_event", self.on_click)
        self._draw_base()

    # ── DRAW BASE GRAPH (normal + erc20 only, internals hidden) ───────
    def _draw_base(self):
        ax = self.ax
        G  = self.G
        pos= self.pos

        all_nodes = list(G.nodes())
        colors    = [_node_base_color(n, self.node_meta, self.start_address)
                     for n in all_nodes]
        sizes     = [self._node_size(n) for n in all_nodes]
        ec        = [self._node_ec(n)   for n in all_nodes]

        self._base_nodes = nx.draw_networkx_nodes(
            G, pos, ax=ax,
            nodelist=all_nodes,
            node_color=colors,
            node_size=sizes,
            edgecolors=ec,
            linewidths=1.8,
            alpha=0.93,
        )

        # Labels — serial numbers
        labels = {n: self.reg.get(n) for n in all_nodes}
        nx.draw_networkx_labels(G, pos, labels, ax=ax,
                                font_size=7.5, font_color="#1a1a2e",
                                font_weight="bold")

        # Normal ETH edges — solid
        normal_edges = [(u, v) for u, v, d in G.edges(data=True)
                        if d.get("tx_type") == "normal"]
        if normal_edges:
            self._base_edges_normal = ax.collections + ax.patches  # dummy ref
            nx.draw_networkx_edges(
                G, pos, edgelist=normal_edges, ax=ax,
                edge_color=[self._edge_color(v) for u, v in normal_edges],
                style="solid", arrows=True, arrowsize=12,
                connectionstyle="arc3,rad=0.05", width=1.0,
            )

        # ERC-20 edges — dotted
        erc20_edges = [(u, v) for u, v, d in G.edges(data=True)
                       if d.get("tx_type") == "erc20"]
        if erc20_edges:
            nx.draw_networkx_edges(
                G, pos, edgelist=erc20_edges, ax=ax,
                edge_color=[self._edge_color(v) for u, v in erc20_edges],
                style="dotted", arrows=True, arrowsize=10,
                connectionstyle="arc3,rad=0.08", width=0.9,
            )

        # NOTE: internal edges are NOT drawn here — hidden by design
        self._draw_legend()
        self._draw_banner()
        self.fig.canvas.draw_idle()

    def _node_size(self, n):
        meta = self.node_meta.get(n.lower(), {})
        dep  = meta.get("depth", 1)
        if n.lower() == self.start_address.lower(): return 2400
        if dep == 1: return 1600
        return 1050

    def _node_ec(self, n):
        meta = self.node_meta.get(n.lower(), {})
        if meta.get("truncated"):   return "#FFD700"
        if meta.get("category") == "mixer": return "#8B0000"
        return "#1a1a2e"

    def _edge_color(self, to_node):
        meta = self.node_meta.get(to_node.lower(), {})
        cat  = meta.get("category")
        return CAT_COLOR.get(cat, "#90CAF9")

    # ── CLICK HANDLER ─────────────────────────────────────────────────
    def on_click(self, event):
        if event.inaxes != self.ax:
            return

        # Right-click or middle-click → reset
        if event.button in (2, 3):
            self._reset()
            return

        # Find nearest node
        cx, cy    = event.xdata, event.ydata
        best, bd  = None, float("inf")
        for node, (nx_, ny_) in self.pos.items():
            d = ((cx - nx_) ** 2 + (cy - ny_) ** 2) ** 0.5
            if d < bd:
                bd = d; best = node

        # Click on empty space → reset
        if bd > 0.10:
            self._reset()
            return

        # Same node clicked again → reset
        if best == self._active_node:
            self._reset()
            return

        self._reset(redraw=False)
        self._highlight_chain(best)

    # ── RESET ─────────────────────────────────────────────────────────
    def _reset(self, redraw=True):
        self._active_node = None
        for artist in self._overlays:
            try:
                artist.remove()
            except Exception:
                pass
        self._overlays.clear()
        for panel in self._panels:
            try:
                panel.remove()
            except Exception:
                pass
        self._panels.clear()

        # Restore base graph opacity
        self.ax.cla()
        self._draw_base()
        if redraw:
            self.fig.canvas.draw_idle()

    # ── CHAIN HIGHLIGHT ───────────────────────────────────────────────
    def _highlight_chain(self, clicked_node):
        self._active_node = clicked_node
        ax  = self.ax
        G   = self.G
        pos = self.pos

        chain_nodes, chain_edges, path_strings = get_full_chain(G, clicked_node)

        all_nodes = list(G.nodes())

        # ── 1. Redraw all nodes dim/bright ────────────────────────────
        dim_nodes    = [n for n in all_nodes if n not in chain_nodes]
        bright_nodes = [n for n in all_nodes if n in chain_nodes]

        # Dim non-chain nodes
        if dim_nodes:
            dim_colors = [_dim(_node_base_color(n, self.node_meta,
                                                 self.start_address))
                          for n in dim_nodes]
            obj = nx.draw_networkx_nodes(
                G, pos, ax=ax, nodelist=dim_nodes,
                node_color=dim_colors,
                node_size=[self._node_size(n) for n in dim_nodes],
                edgecolors=[(0, 0, 0, DIM_ALPHA)] * len(dim_nodes),
                linewidths=0.5,
            )
            self._overlays.append(obj)

        # Bright chain nodes (2x size, bold border)
        for n in bright_nodes:
            base_col = _node_base_color(n, self.node_meta, self.start_address)
            is_clicked = (n == clicked_node)
            size    = self._node_size(n) * (2.2 if is_clicked else 1.65)
            obj = nx.draw_networkx_nodes(
                G, pos, ax=ax, nodelist=[n],
                node_color=[base_col],
                node_size=[size],
                edgecolors=[HIGHLIGHT if is_clicked else "#FF8F00"],
                linewidths=3.5 if is_clicked else 2.5,
                alpha=1.0,
            )
            self._overlays.append(obj)

        # Bright chain node labels
        chain_labels = {n: self.reg.get(n) for n in bright_nodes}
        txt_objs = nx.draw_networkx_labels(
            G, pos, chain_labels, ax=ax,
            font_size=9, font_color="#1a1a2e", font_weight="bold",
        )
        for t in txt_objs.values():
            self._overlays.append(t)

        # Dim non-chain labels
        dim_labels = {n: self.reg.get(n) for n in dim_nodes}
        for n, lbl in dim_labels.items():
            x, y = pos[n]
            t = ax.text(x, y, lbl, fontsize=6, color=(0, 0, 0, DIM_ALPHA),
                        ha="center", va="center", fontweight="bold")
            self._overlays.append(t)

        # ── 2. Draw all edges dim / chain-highlighted ─────────────────
        # Dim all base edges first (by redrawing them transparent)
        for u, v, d in G.edges(data=True):
            ttype = d.get("tx_type", "normal")
            if ttype == "internal":
                continue  # internal never shown in base
            in_chain = (u, v) in chain_edges
            alpha    = 1.0 if in_chain else DIM_ALPHA
            color    = HIGHLIGHT if in_chain else "#90CAF9"
            style    = "solid" if ttype == "normal" else "dotted"
            width    = 2.5 if in_chain else 0.5
            objs = nx.draw_networkx_edges(
                G, pos, edgelist=[(u, v)], ax=ax,
                edge_color=[(to_rgba(color)[:3] + (alpha,))],
                style=style, arrows=in_chain, arrowsize=14,
                connectionstyle="arc3,rad=0.05",
                width=width,
            )
            if objs:
                self._overlays.extend(objs if hasattr(objs, '__iter__') else [objs])

        # ── 3. [NEW-2] Draw internal edges ONLY for chain nodes ────────
        internal_chain_edges = [
            (u, v) for u, v, d in G.edges(data=True)
            if d.get("tx_type") == "internal"
            and u in chain_nodes and v in chain_nodes
        ]
        if internal_chain_edges:
            objs = nx.draw_networkx_edges(
                G, pos, edgelist=internal_chain_edges, ax=ax,
                edge_color=["#FF6D00"] * len(internal_chain_edges),
                style="dashed", arrows=True, arrowsize=13,
                connectionstyle="arc3,rad=0.12",
                width=2.2,
            )
            if objs:
                self._overlays.extend(
                    objs if hasattr(objs, "__iter__") else [objs])

            # Label internal edges with small tag
            for u, v in internal_chain_edges:
                ux, uy = pos[u]; vx, vy = pos[v]
                mx, my = (ux + vx) / 2, (uy + vy) / 2
                t = ax.text(mx, my, "INT", fontsize=6,
                            color="#FF6D00", ha="center", va="center",
                            bbox=dict(boxstyle="round,pad=0.15",
                                      facecolor="white", edgecolor="#FF6D00",
                                      linewidth=0.8, alpha=0.85))
                self._overlays.append(t)

        # ── 4. TWO INFO PANELS ────────────────────────────────────────
        self._draw_node_panel(clicked_node, chain_nodes, internal_chain_edges)
        self._draw_chain_panel(clicked_node, chain_nodes, chain_edges,
                               path_strings, internal_chain_edges)

        self.fig.canvas.draw_idle()

    # ── NODE METADATA PANEL (left side) ───────────────────────────────
    def _draw_node_panel(self, node, chain_nodes, internal_edges):
        meta    = self.node_meta.get(node.lower(), {})
        serial  = self.reg.get(node)
        cat     = meta.get("category") or "—"
        lab     = meta.get("label")    or "Unknown"
        trunc   = meta.get("truncated", False)
        depth   = meta.get("depth", "?")

        in_e  = list(self.G.in_edges(node, data=True))
        out_e = list(self.G.out_edges(node, data=True))

        recv_eth = sum(d.get("value_eth", 0) for _, _, d in in_e)
        sent_eth = sum(d.get("value_eth", 0) for _, _, d in out_e)

        recv_tok, sent_tok = {}, {}
        for _, _, d in in_e:
            if d.get("tx_type") == "erc20" and d.get("value_token"):
                s = d.get("token_symbol", "?")
                recv_tok[s] = recv_tok.get(s, 0) + d["value_token"]
        for _, _, d in out_e:
            if d.get("tx_type") == "erc20" and d.get("value_token"):
                s = d.get("token_symbol", "?")
                sent_tok[s] = sent_tok.get(s, 0) + d["value_token"]

        latest, lts = None, -1
        for _, _, d in in_e + out_e:
            ts = int(d.get("timestamp", 0))
            if ts > lts:
                lts = ts; latest = d

        if latest:
            dt     = datetime.datetime.utcfromtimestamp(int(latest["timestamp"]))
            ts_str = dt.strftime("%Y-%m-%d  %H:%M UTC")
            gwei   = round(int(latest.get("gas_price", 0)) / 1e9, 2)
            err    = "Yes ⚠" if latest.get("is_error") == "1" else "No"
            l_hash = latest.get("tx_hash", "?")[:16] + "…"
            l_type = latest.get("tx_type", "?")
        else:
            ts_str = l_hash = l_type = "—"; gwei = 0; err = "—"

        int_cnt  = sum(1 for u, v in internal_edges
                       if u == node or v == node)
        chain_cnt= len(chain_nodes) - 1

        lines = [
            "  ╔══════ NODE DETAILS ══════╗",
            f"  Serial    {serial}",
            f"  Depth     {depth}",
            f"  Address   {node[:12]}…{node[-6:]}",
            "  ─────────────────────────────",
            f"  Label     {lab}",
            f"  Category  {cat}",
            f"  Truncated {'YES ⚠' if trunc else 'No'}",
            "  ─────────────────────────────",
            f"  Chain size  {chain_cnt} related wallet(s)",
            f"  Internal tx {int_cnt} visible (on chain only)",
            "  ─────────────────────────────",
            f"  Txs IN    {len(in_e)}   Recv ETH {recv_eth:.5f}",
            f"  Txs OUT   {len(out_e)}   Sent ETH {sent_eth:.5f}",
        ]
        for sym, amt in list(recv_tok.items())[:3]:
            lines.append(f"  Recv {sym:<8}  {amt:,.4f}")
        for sym, amt in list(sent_tok.items())[:3]:
            lines.append(f"  Sent {sym:<8}  {amt:,.4f}")
        lines += [
            "  ─────────────────────────────",
            f"  Latest    {ts_str}",
            f"  Tx Type   {l_type}",
            f"  Hash      {l_hash}",
            f"  Gas       {gwei} Gwei | Error: {err}",
            "",
            "  Right-click to reset view",
        ]

        box_color = {"mixer": "#FFCCCC", "bridge": "#CCE5FF",
                     "exchange": "#CCFFCC", "contract": "#FFF5CC"
                     }.get(cat, "#FFFDE7")
        edge_color= {"mixer": "#CC0000", "bridge": "#0055AA",
                     "exchange": "#007700"}.get(cat, "#FF8F00")

        panel = self.ax.text(
            0.002, 0.99, "\n".join(lines),
            transform=self.ax.transAxes,
            fontsize=7.2, fontfamily="monospace", color="#1a1a2e",
            va="top", ha="left",
            bbox=dict(boxstyle="round,pad=0.6",
                      facecolor=box_color, edgecolor=edge_color,
                      linewidth=1.8, alpha=0.97),
            zorder=20,
        )
        self._panels.append(panel)

    # ── CHAIN PATH PANEL (right side) ─────────────────────────────────
    def _draw_chain_panel(self, clicked_node, chain_nodes, chain_edges,
                          path_strings, internal_edges):
        serial = self.reg.get(clicked_node)

        # Build chain serial list sorted by depth
        chain_sorted = sorted(
            chain_nodes,
            key=lambda n: self.node_meta.get(n.lower(), {}).get("depth", 99)
        )

        lines = [
            "  ╔══════ TRANSACTION CHAIN ══════╗",
            f"  Clicked: {serial}",
            f"  Chain size: {len(chain_nodes)} wallet(s)",
            "  ─────────────────────────────────",
            "  CHAIN WALLETS (by depth):",
        ]

        for n in chain_sorted:
            m    = self.node_meta.get(n.lower(), {})
            ser  = self.reg.get(n)
            dep  = m.get("depth", "?")
            lab  = m.get("label", "")
            cat  = m.get("category", "")
            tag  = ""
            if n == clicked_node: tag = " ◄ SELECTED"
            elif cat == "mixer":    tag = " 🚨"
            elif cat == "bridge":   tag = " 🌉"
            elif cat == "exchange": tag = " 🏦"
            lab_str = f"  ({lab})" if lab else ""
            lines.append(f"    D{dep}  {ser}{lab_str}{tag}")

        lines += [
            "  ─────────────────────────────────",
            "  FUND FLOW PATHS:",
        ]
        # Replace raw addresses with serials in path strings
        for path in path_strings[:6]:
            hops = path.split(" → ")
            serial_path = " → ".join(self.reg.get(h) for h in hops)
            # Truncate if too long
            if len(serial_path) > 42:
                serial_path = serial_path[:42] + "…"
            lines.append(f"    {serial_path}")

        lines += [
            "  ─────────────────────────────────",
            "  CHAIN TRANSACTIONS:",
        ]
        # List up to 8 chain edges
        chain_tx_shown = 0
        for u, v, d in self.G.edges(data=True):
            if (u, v) not in chain_edges:
                continue
            if chain_tx_shown >= 8:
                remaining = sum(1 for uu, vv, _ in self.G.edges(data=True)
                                if (uu, vv) in chain_edges) - 8
                lines.append(f"    … and {remaining} more")
                break
            ttype = d.get("tx_type", "normal")
            if ttype in ("normal", "internal"):
                val = f"{d.get('value_eth', 0):.5f} ETH"
            else:
                val = f"{d.get('value_token', 0):,.4f} {d.get('token_symbol', '?')}"
            fsn = self.reg.get(u); tsn = self.reg.get(v)
            int_tag = " [INT]" if ttype == "internal" else ""
            lines.append(f"    {fsn}→{tsn}  {val}{int_tag}")
            chain_tx_shown += 1

        if internal_edges:
            int_chain = [(u, v) for u, v in internal_edges
                         if u in chain_nodes and v in chain_nodes]
            if int_chain:
                lines += [
                    "  ─────────────────────────────────",
                    f"  INTERNAL TXS (shown dashed orange):",
                ]
                for u, v in int_chain[:4]:
                    lines.append(f"    {self.reg.get(u)} → {self.reg.get(v)}")

        panel = self.ax.text(
            0.998, 0.99, "\n".join(lines),
            transform=self.ax.transAxes,
            fontsize=7.2, fontfamily="monospace", color="#1a1a2e",
            va="top", ha="right",
            bbox=dict(boxstyle="round,pad=0.6",
                      facecolor="#E8F5E9", edgecolor="#FFD700",
                      linewidth=2.0, alpha=0.97),
            zorder=20,
        )
        self._panels.append(panel)

    # ── LEGEND ────────────────────────────────────────────────────────
    def _draw_legend(self):
        patches = [
            mpatches.Patch(color="#FF5722",  label="W-000  Seed wallet"),
            mpatches.Patch(color="#64B5F6",  label="Depth 1 recipients"),
            mpatches.Patch(color="#81C784",  label="Depth 2 sub-recipients"),
            mpatches.Patch(color="#E53935",  label="🚨 Mixer (flagged)"),
            mpatches.Patch(color="#1565C0",  label="🌉 Cross-chain bridge"),
            mpatches.Patch(color="#2E7D32",  label="🏦 Exchange hot wallet"),
            Line2D([0],[0],color="#90CAF9",  lw=2, label="Normal ETH tx"),
            Line2D([0],[0],color="#CE93D8",  lw=2, linestyle=":",
                   label="ERC-20 token tx"),
            Line2D([0],[0],color="#FF6D00",  lw=2, linestyle="--",
                   label="Internal tx (click to reveal)"),
            mpatches.Patch(facecolor="#FFD700", edgecolor="#FFD700",
                           linewidth=2, label="Chain highlight"),
            mpatches.Patch(facecolor="none",  edgecolor="#FFD700",
                           linewidth=2.5, label="⚠ Data truncated"),
        ]
        self.ax.legend(handles=patches, loc="lower left",
                       fontsize=7.5, framealpha=0.92, ncol=2)

    # ── TITLE BANNER ──────────────────────────────────────────────────
    def _draw_banner(self):
        s = self.stats
        depth_str = "  |  ".join(
            f"D{d}:{c}" for d, c in sorted(s["depth_splits"].items()))
        type_str  = (f"ETH:{s['type_splits']['normal']}  "
                     f"Internal:{s['type_splits']['internal']}  "
                     f"ERC-20:{s['type_splits']['erc20']}")
        warn = ""
        if s["mixer_hits"]:    warn += f"  🚨{s['mixer_hits']} MIXER"
        if s["bridge_hits"]:   warn += f"  🌉{s['bridge_hits']} BRIDGE"
        if s["truncated_cnt"]: warn += f"  ⚠{s['truncated_cnt']} TRUNCATED"

        self.ax.set_title(
            f"W-000 (Seed) → {self.start_address[:14]}…   "
            f"Wallets:{s['all_wallets']}   "
            f"Txs:{s['total_txs']}   "
            f"ETH:{s['total_eth']:.4f}\n"
            f"{type_str}   {depth_str}"
            f"   [Click node to trace chain  |  Right-click to reset]"
            + (f"\n{warn}" if warn else ""),
            fontsize=8.5, pad=12, color="#1a1a2e",
            fontfamily="monospace",
            bbox=dict(boxstyle="round,pad=0.5",
                      facecolor="#bbdefb", edgecolor="#2196F3", alpha=0.92),
        )
        self.ax.set_axis_off()

# ══════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════
ETHERSCAN_API_KEY  = "455U2ZYGFAIMNU24BWB7NIRWG2HN9A1JSS"
start_address      = "0x20Ff49EA3385B6488946430Ed1d4De6d91b43cAd"
MAX_DEPTH          = 2
MAX_TXS_PER_WALLET = 50

if __name__ == "__main__":
    if ETHERSCAN_API_KEY == "your api key":
        print("Set a valid Etherscan API key before running.")
    else:
        G, node_meta, reg, edge_list = trace_transactions(
            start_address, ETHERSCAN_API_KEY,
            max_depth=MAX_DEPTH,
            max_txs_per_wallet=MAX_TXS_PER_WALLET,
        )

        stats = compute_stats(G, start_address, node_meta)

        # ── Clean terminal summary ────────────────────────────────────
        print("═" * 65)
        print("  SUMMARY")
        print("─" * 65)
        for k, v in [
            ("Direct splinters (D1)", stats["direct_splinters"]),
            ("Total wallets",         stats["all_wallets"]),
            ("Total transactions",    stats["total_txs"]),
            ("ETH from seed",         f"{stats['seed_eth']:.5f} ETH"),
            ("ETH total (graph)",     f"{stats['total_eth']:.5f} ETH"),
            ("Normal ETH txs",        stats["type_splits"]["normal"]),
            ("Internal ETH txs",      stats["type_splits"]["internal"]),
            ("ERC-20 txs",            stats["type_splits"]["erc20"]),
            ("Mixer hits",            stats["mixer_hits"]),
            ("Bridge hits",           stats["bridge_hits"]),
            ("Exchange hits",         stats["exchange_hits"]),
            ("Truncated wallets",     stats["truncated_cnt"]),
        ]:
            print(f"  {k:<28} {v}")

        if stats["token_totals"]:
            print("─" * 65)
            for sym, amt in stats["token_totals"].items():
                print(f"  Token {sym:<10}              {amt:,.4f}")

        print("─" * 65)
        print("  WALLET INDEX  (all discovered wallets)")
        print(f"  {'Serial':<14} {'Depth':<7} {'Category':<12} "
              f"{'ETH recv':<14} {'Address'}")
        print("  " + "─" * 60)
        for addr_l, meta in sorted(
                node_meta.items(),
                key=lambda x: x[1].get("serial", "W-999")):
            print(f"  {meta.get('serial','?'):<14} "
                  f"{meta.get('depth','?'):<7} "
                  f"{(meta.get('category') or '—'):<12} "
                  f"{meta.get('recv_eth',0):<14.5f} "
                  f"{addr_l}")

        print("─" * 65)
        print("  TRANSACTION LOG  (all edges, ordered)")
        print(f"  {'#':<5} {'From':<10} {'To':<10} "
              f"{'Value':<22} {'Type':<10} {'Block'}")
        print("  " + "─" * 65)
        for i, e in enumerate(edge_list, 1):
            val = (f"{e['value_eth']:.5f} ETH"
                   if e["tx_type"] in ("normal", "internal")
                   else f"{e['value_token']:,.4f} {e['token_symbol']}")
            print(f"  {i:<5} {e['from_serial']:<10} {e['to_serial']:<10} "
                  f"{val:<22} {e['tx_type']:<10} {e['block']}")
        print("═" * 65 + "\n")

        # ── Interactive graph ─────────────────────────────────────────
        if G.number_of_nodes() > 0:
            fig, ax = plt.subplots(figsize=(18, 11))
            fig.patch.set_facecolor("#f0f4f8")
            ax.set_facecolor("#f0f4f8")

            pos = nx.spring_layout(G, k=0.6, seed=42)

            handler = ChainClickHandler(
                fig, ax, G, pos, node_meta, reg, start_address, stats)

            print("  Graph window open.")
            print("  LEFT CLICK  a node  → highlight its full transaction chain")
            print("              Internal txs appear (dashed orange) on chain only")
            print("  RIGHT CLICK anywhere → reset to default view\n")

            plt.tight_layout()
            plt.show()