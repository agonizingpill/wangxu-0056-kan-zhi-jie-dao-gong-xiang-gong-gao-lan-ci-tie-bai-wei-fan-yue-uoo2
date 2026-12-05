"""Seed the Wenyuan board with synthetic overdispersed flip observations."""
import math
from random import Random

SLOTS = ("RAIL-EYE", "RAIL-MID", "RAIL-EDGE", "RAIL-911")
BASE_RATE = (19.0, 10.0, 4.6, 19.0)


def sample_poisson(rng, average):
    limit = math.exp(-average)
    roll = rng.random()
    count = 0
    while roll > limit:
        roll *= rng.random()
        count += 1
    return count


def seed(conn):
    conn.execute(
        "INSERT INTO street_boards(code,location) VALUES ('WY-STREET','文苑街角公告栏') ON CONFLICT(code) DO NOTHING",
    )
    conn.execute(
        """
        INSERT INTO magnetic_slots(code,board,visibility,clear_width_mm,emergency_only) VALUES
           ('RAIL-EYE','WY-STREET','eye',280,false), ('RAIL-MID','WY-STREET','middle',300,false),
           ('RAIL-EDGE','WY-STREET','edge',170,false), ('RAIL-911','WY-STREET','eye',310,true)
        ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO permit_notices(code,board,permit_ref,category,tile_width_mm,priority_rank,valid_from,valid_until)
        VALUES ('NOTE-A11','WY-STREET','WY-PERMIT-11','service',150,1,'2026-11-28T08:00:00+08:00','2026-11-28T15:00:00+08:00'),
               ('NOTE-A12','WY-STREET','WY-PERMIT-12','activity',200,2,'2026-11-28T08:00:00+08:00','2026-11-28T16:00:00+08:00'),
               ('NOTE-URG','WY-STREET','WY-PERMIT-81','emergency',210,99,'2026-11-28T08:00:00+08:00','2026-11-28T13:00:00+08:00')
        ON CONFLICT(code) DO NOTHING
        """
    )
    rng = Random(56201)
    examples = []
    for slot_index, slot in enumerate(SLOTS):
        for run in range(28):
            category = "emergency" if slot == "RAIL-911" else ("activity" if run % 2 else "service")
            rainy = run % 4 == 0
            visits = 90 + (run * 13 + slot_index * 7) % 130
            avg = BASE_RATE[slot_index] * (visits / 100) * (.82 if rainy else 1)
            dispersion = .17
            noisy = rng.gammavariate(1 / dispersion, avg * dispersion)
            flips = min(visits, sample_poisson(rng, noisy))
            examples.append((f"FLIP-{slot_index + 1}-{run:02}", slot, category, visits, flips, rainy))
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO flip_histories(source_ref,board,slot,category,visits,flips,rainy)
            VALUES (%s,'WY-STREET',%s,%s,%s,%s,%s) ON CONFLICT(source_ref) DO NOTHING
            """,
            examples,
        )
    _seed_borrow_scenario(conn)


def _seed_borrow_scenario(conn):
    """A rainy-sparse new board borrowing a data-rich neighbor through an active grant."""
    conn.execute(
        """
        INSERT INTO street_boards(code,location) VALUES
          ('WY-NEW','文苑东巷新公告栏'), ('WY-NEIGH','文苑西巷邻公告栏')
        ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO magnetic_slots(code,board,visibility,clear_width_mm,emergency_only) VALUES
          ('NEW-EYE','WY-NEW','eye',280,false),
          ('NEW-MID','WY-NEW','middle',300,false),
          ('NEW-EDGE','WY-NEW','edge',170,false),
          ('NB-EYE','WY-NEIGH','eye',280,false),
          ('NB-MID','WY-NEIGH','middle',300,false),
          ('NB-EDGE','WY-NEIGH','edge',170,false)
        ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO permit_notices(code,board,permit_ref,category,tile_width_mm,priority_rank,valid_from,valid_until)
        VALUES ('NOTE-N1','WY-NEW','WY-PERMIT-N1','service',150,1,
                '2026-11-28T08:00:00+08:00','2026-11-28T16:00:00+08:00')
        ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO board_access_grants(holder_board,donor_board,valid_from,valid_until,granted_by)
        SELECT 'WY-NEW','WY-NEIGH','2026-11-28T00:00:00+08:00','2027-11-28T00:00:00+08:00','admin'
        WHERE NOT EXISTS (
            SELECT 1 FROM board_access_grants
            WHERE holder_board='WY-NEW' AND donor_board='WY-NEIGH' AND revoked_at IS NULL
        )
        """
    )
    rng = Random(71823)
    rows = []
    # Sparse holder: 18 windows, only two of them rainy; three rows are check-only holdouts.
    new_slots = (("NEW-EYE", 16.0), ("NEW-MID", 9.0), ("NEW-EDGE", 4.0))
    for slot_index, (slot, base) in enumerate(new_slots):
        for run in range(6):
            rainy = (slot_index == 0 and run in (1, 4))
            visits = 95 + (run * 17 + slot_index * 11) % 110
            avg = base * (visits / 100) * (0.8 if rainy else 1)
            flips = min(visits, sample_poisson(rng, rng.gammavariate(1 / 0.17, avg * 0.17)))
            rows.append((f"NEW-FLIP-{slot_index + 1}-{run:02}", "WY-NEW", slot,
                         "activity" if run % 2 else "service", visits, flips, rainy, run == 5))
    # Data-rich neighbor: 42 windows across the same three visibility levels.
    neigh_slots = (("NB-EYE", 18.0), ("NB-MID", 9.5), ("NB-EDGE", 4.2))
    for slot_index, (slot, base) in enumerate(neigh_slots):
        for run in range(14):
            rainy = run % 4 == 0
            visits = 90 + (run * 13 + slot_index * 7) % 130
            avg = base * (visits / 100) * (0.82 if rainy else 1)
            flips = min(visits, sample_poisson(rng, rng.gammavariate(1 / 0.17, avg * 0.17)))
            rows.append((f"NB-FLIP-{slot_index + 1}-{run:02}", "WY-NEIGH", slot,
                         "activity" if run % 2 else "service", visits, flips, rainy, False))
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO flip_histories(source_ref,board,slot,category,visits,flips,rainy,evaluation_holdout)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(source_ref) DO NOTHING
            """,
            rows,
        )
