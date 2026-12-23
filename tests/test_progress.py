"""Progress: the dashboard files stay fresh while a tick is long."""
from nta_agent.runtime.progress import Progress


def test_progress_writes_every_few_seconds_and_never_hurts():
    t, wrote = [0.0], []
    p = Progress(wrote.append, clock=lambda: t[0])
    for t[0] in (1, 4, 5, 6, 9, 11):
        p()
    assert wrote == [0.0, 0.0]
    p.tick_done()
    t[0] = 17
    p()
    assert wrote[-1] == 11

    def bad(_since):
        raise RuntimeError("disk")
    q = Progress(bad, clock=lambda: t[0])
    t[0] = 99
    q()
