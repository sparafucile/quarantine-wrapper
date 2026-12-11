"""Bound the in-memory flow store of mitmweb.

mitmproxy (12.x) keeps every flow in the View store until someone clears it in
the UI; there is no built-in cap. On a long-running egress proxy this grows
until the container is OOM-killed. This addon removes the oldest finished,
unmarked flows once the store exceeds a flow count or a stored-body byte budget.

- Live (unfinished) flows are never removed: View.remove() would kill them.
- Marked flows are kept (deliberately pinned in the UI for debugging).
- 0 disables the respective limit.
"""
import logging

from mitmproxy import ctx

DEFAULT_COUNT = 1000
DEFAULT_BYTES = 256 * 1024 * 1024


def flow_bytes(flow) -> int:
    """Approximate retained body bytes of a flow (headers are negligible)."""
    size = 0
    for msg in (getattr(flow, "request", None), getattr(flow, "response", None)):
        if msg is not None and msg.raw_content is not None:
            size += len(msg.raw_content)
    ws = getattr(flow, "websocket", None)
    if ws is not None:
        size += sum(len(m.content) for m in ws.messages)
    for attr in ("messages",):  # tcp/udp flows
        for m in getattr(flow, attr, None) or ():
            size += len(m.content)
    return size


class FlowLimit:
    def __init__(self):
        self.removed = 0

    def load(self, loader):
        loader.add_option(
            "flow_limit_count", int, DEFAULT_COUNT,
            "Maximum number of flows kept in the view store (0 = unlimited).",
        )
        loader.add_option(
            "flow_limit_bytes", int, DEFAULT_BYTES,
            "Maximum stored body bytes of all flows in the view store (0 = unlimited).",
        )

    def trim(self) -> int:
        view = ctx.master.addons.get("view")
        if view is None:
            return 0
        max_count = ctx.options.flow_limit_count
        max_bytes = ctx.options.flow_limit_bytes
        store = view._store  # OrderedDict, insertion order = oldest first
        count = len(store)
        total = sum(flow_bytes(f) for f in store.values()) if max_bytes > 0 else 0

        def over():
            return (max_count > 0 and count > max_count) or (max_bytes > 0 and total > max_bytes)

        if not over():
            return 0
        removed = 0
        for flow in list(store.values()):
            if not over():
                break
            if flow.live or flow.marked:
                continue
            size = flow_bytes(flow) if max_bytes > 0 else 0
            view.remove([flow])  # one at a time: no ALERT log per batch
            count -= 1
            total -= size
            removed += 1
        if removed:
            self.removed += removed
            logging.debug("flow_limit: removed %d old flows (store=%d)", removed, count)
        return removed

    # Trim whenever a flow finishes.
    def response(self, flow):
        self.trim()

    def error(self, flow):
        self.trim()

    def websocket_end(self, flow):
        self.trim()

    def tcp_end(self, flow):
        self.trim()

    def udp_end(self, flow):
        self.trim()

    def dns_response(self, flow):
        self.trim()


addons = [FlowLimit()]
