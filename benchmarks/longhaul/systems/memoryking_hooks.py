"""Arm `memoryking_hooks`: MemoryKing at the commit under test, semantic search on, fed as its hooks feed a
store (`ingest = "hooks"`: the whole session as one record and the user's turns joined as a second one) and
asked exactly as `memoryking_semantic` is. `t5-run` leaves the way of feeding as declared here."""

from .memoryking import create_semantic


def create():
    system = create_semantic()
    system.name = "memoryking_hooks"
    system.ingest = "hooks"
    system.fixed_ingest = True
    return system
