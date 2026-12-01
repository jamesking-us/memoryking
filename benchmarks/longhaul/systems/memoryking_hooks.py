"""Arm `memoryking_hooks`: MemoryKing at the commit under test, semantic search on, fed by its own save hook
(`ingest = "hooksave"`: `host_hooks.save` run on a transcript of each session, so the parts and the user's turns
that this checkout's hook stores) and asked exactly as `memoryking_semantic` is. `t5-run` leaves the way of feeding as declared here."""

from .memoryking import create_semantic


def create():
    system = create_semantic()
    system.name = "memoryking_hooks"
    system.ingest = "hooksave"
    system.fixed_ingest = True
    return system
