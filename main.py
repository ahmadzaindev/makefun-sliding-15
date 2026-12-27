"""Exact optimal solver for the 4x4 sliding 15-puzzle.

For each board in the input file this prints the minimum number of
single-tile slides needed to reach the solved board
(1 2 3 4 / 5 6 7 8 / 9 10 11 12 / 13 14 15 0), one answer per line.

Method
------
A* search (bucket queue ordered by f = g + h, preferring the largest g
within one f) with an additive pattern-database heuristic:

* The 15 tiles are split into three disjoint groups of five in six
  different ways ("partitions").  For one group, a precomputed table
  gives, for every placement of its five tiles, a lower bound on the
  number of moves of those tiles in any solution: the exact abstract
  distance of the group (blank free to be anywhere at the start of the
  abstract problem, pattern tiles home and the blank home at the end,
  only moves of pattern tiles counted), minimised over the blank's
  starting cell.  Summing the three groups of one partition therefore
  lower-bounds the solution length, and the heuristic is the maximum
  of the six partition sums, so it never overestimates.
* The tables store only the excess over the Manhattan distance of the
  group's tiles, one byte per placement of five tiles
  (16**5 = 1048576 entries per table, 18 tables).  They are kept in
  tables.txt as base64 text of one LZMA stream and unpacked once per
  run.  Work done before submission is not timed; the unpacking is.
* The heuristic is admissible but not consistent (minimising over the
  blank can make it drop by more than one along a move), so the search
  keeps the best g known for every board reached, reopens a board when
  a smaller g is found, lets the bucket pointer move back when a child
  has a smaller f than its parent, and only returns the goal when it
  is taken from the smallest non-empty f bucket.  That makes the
  returned number provably the fewest moves: every board that could
  lead to a shorter solution has f below the answer and is expanded
  first.

Input protocol: read the single /input/<id>.in file (the directory is
MAKEFUN_INPUT_DIR when set) and write /output/<id>.out
(MAKEFUN_OUTPUT_DIR when set).  With no input directory present, read
standard input and write standard output, for local use.  A file holds
1 to 14 boards back to back, four lines of four integers each, with no
count and no separator.
"""

import base64
import lzma
import os
import sys

# Six partitions of the tiles into three disjoint groups of five.
# The order of tiles inside a group fixes the digit order of its table
# index (tile i of a group sits in nibble i of the index).
PARTITIONS = (
    ((1, 2, 3, 4, 8), (7, 6, 5, 9, 10), (11, 12, 15, 14, 13)),
    ((1, 2, 5, 6, 13), (3, 4, 7, 8, 14), (9, 10, 11, 12, 15)),
    ((1, 5, 9, 13, 2), (6, 10, 14, 3, 7), (11, 15, 4, 8, 12)),
    ((1, 2, 5, 6, 9), (3, 4, 7, 8, 12), (10, 11, 13, 14, 15)),
    ((1, 2, 3, 5, 6), (9, 10, 13, 14, 15), (4, 7, 8, 11, 12)),
    ((1, 2, 3, 4, 5), (6, 7, 8, 9, 10), (11, 12, 13, 14, 15)),
)
N_PART = len(PARTITIONS)
TABLE_SIZE = 16 ** 5

# Neighbour cells of each cell (blank moves), fixed order.
NEIGHBOURS = []
for _cell in range(16):
    _row, _col = divmod(_cell, 4)
    _ns = []
    if _row > 0:
        _ns.append(_cell - 4)
    if _row < 3:
        _ns.append(_cell + 4)
    if _col > 0:
        _ns.append(_cell - 1)
    if _col < 3:
        _ns.append(_cell + 1)
    NEIGHBOURS.append(tuple(_ns))
NEIGHBOURS = tuple(NEIGHBOURS)

# MANHATTAN[tile][cell]: distance from cell to the tile's home cell.
MANHATTAN = [[0] * 16 for _ in range(16)]
for _tile in range(1, 16):
    _grow, _gcol = divmod(_tile - 1, 4)
    for _cell in range(16):
        _row, _col = divmod(_cell, 4)
        MANHATTAN[_tile][_cell] = abs(_row - _grow) + abs(_col - _gcol)

# MANHATTAN_DELTA[tile][blank][neighbour]: change in the tile's
# Manhattan distance when it slides from neighbour into blank.
MANHATTAN_DELTA = [[[0] * 16 for _ in range(16)] for _ in range(16)]
for _tile in range(1, 16):
    for _blank in range(16):
        for _nb in range(16):
            MANHATTAN_DELTA[_tile][_blank][_nb] = (
                MANHATTAN[_tile][_blank] - MANHATTAN[_tile][_nb]
            )


def load_tables():
    """Unpack tables.txt and build per-tile lookup information.

    Returns tile_info where tile_info[tile][partition] is
    (flat index position, nibble shift, table bytes): the position of
    the tile's group index inside a node's flat index list, the shift
    of the tile's own digit inside that group index, and the group's
    residual table.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "tables.txt"), "rb") as handle:
        packed = base64.b64decode(handle.read())
    raw = lzma.decompress(packed)
    tables = [
        raw[i * TABLE_SIZE:(i + 1) * TABLE_SIZE]
        for i in range(3 * N_PART)
    ]
    tile_info = [[None] * N_PART for _ in range(16)]
    for part in range(N_PART):
        for group in range(3):
            table = tables[3 * part + group]
            for slot, tile in enumerate(PARTITIONS[part][group]):
                tile_info[tile][part] = (3 * part + group, 4 * slot, table)
    return tables, tile_info


def initial_state(board, tables):
    """Blank cell, Manhattan sum, per-partition heuristic values and
    the flat list of group indices for a starting board."""
    pos = [0] * 16
    for cell, tile in enumerate(board):
        pos[tile] = cell
    manh = 0
    for tile in range(1, 16):
        manh += MANHATTAN[tile][pos[tile]]
    index = [0] * (3 * N_PART)
    heur = [0] * N_PART
    for part in range(N_PART):
        total = manh
        for group in range(3):
            value = 0
            for slot, tile in enumerate(PARTITIONS[part][group]):
                value |= pos[tile] << (4 * slot)
            index[3 * part + group] = value
            total += tables[3 * part + group][value]
        heur[part] = total
    return pos[0], manh, heur, index


def solve(board, tables, tile_info):
    """Fewest slides solving one board (a list of 16 ints)."""
    blank, _manh, heur, index = initial_state(board, tables)
    h_max = max(heur)
    if h_max == 0:
        return 0
    key = 0
    for cell, tile in enumerate(board):
        key |= tile << (4 * cell)
    # Node: (board key, blank cell, g, per-partition heuristic values,
    # flat group indices).  The board key packs cell i into nibble i.
    nodes = [(key, blank, 0, heur, index)]
    # Bucket queue by f; each bucket maps g to a stack of node ids and
    # the largest g in the bucket is expanded first, which reaches the
    # goal through far fewer boards than expanding in arrival order.
    buckets = [dict() for _ in range(1024)]
    buckets[h_max][0] = [0]
    g_ptr = [-1] * 1024
    g_ptr[h_max] = 0
    best = {key: 0}
    best_get = best.get
    neighbours = NEIGHBOURS
    delta_table = MANHATTAN_DELTA
    cur_f = h_max
    while cur_f < 1024:
        bucket = buckets[cur_f]
        if not bucket:
            cur_f += 1
            continue
        g_top = g_ptr[cur_f]
        while g_top >= 0 and g_top not in bucket:
            g_top -= 1
        g_ptr[cur_f] = g_top
        if g_top < 0:
            cur_f += 1
            continue
        stack = bucket[g_top]
        node_id = stack.pop()
        if not stack:
            del bucket[g_top]
        key, blank, g, heur, index = nodes[node_id]
        if best_get(key, 999) < g:
            continue  # stale entry; a shorter route to this board won
        if cur_f == g:
            return g  # h = f - g = 0: the solved board, taken at the
            # smallest f still open, so no shorter solution exists
        next_g = g + 1
        shift_blank = 4 * blank
        for nb in neighbours[blank]:
            shift_nb = 4 * nb
            tile = (key >> shift_nb) & 15
            child_key = key + (tile << shift_blank) - (tile << shift_nb)
            if best_get(child_key, 999) <= next_g:
                continue
            dm = delta_table[tile][blank][nb]
            info = tile_info[tile]
            child_heur = heur[:]
            child_index = index[:]
            move = blank - nb
            # One residual lookup per partition: only the group holding
            # the moved tile changes its index.  Unrolled over the six
            # partitions because this is the hot loop of the search.
            slot, shift, table = info[0]
            old_index = index[slot]
            new_index = old_index + (move << shift)
            child_index[slot] = new_index
            value0 = heur[0] + dm + table[new_index] - table[old_index]
            child_heur[0] = value0
            slot, shift, table = info[1]
            old_index = index[slot]
            new_index = old_index + (move << shift)
            child_index[slot] = new_index
            value1 = heur[1] + dm + table[new_index] - table[old_index]
            child_heur[1] = value1
            slot, shift, table = info[2]
            old_index = index[slot]
            new_index = old_index + (move << shift)
            child_index[slot] = new_index
            value2 = heur[2] + dm + table[new_index] - table[old_index]
            child_heur[2] = value2
            slot, shift, table = info[3]
            old_index = index[slot]
            new_index = old_index + (move << shift)
            child_index[slot] = new_index
            value3 = heur[3] + dm + table[new_index] - table[old_index]
            child_heur[3] = value3
            slot, shift, table = info[4]
            old_index = index[slot]
            new_index = old_index + (move << shift)
            child_index[slot] = new_index
            value4 = heur[4] + dm + table[new_index] - table[old_index]
            child_heur[4] = value4
            slot, shift, table = info[5]
            old_index = index[slot]
            new_index = old_index + (move << shift)
            child_index[slot] = new_index
            value5 = heur[5] + dm + table[new_index] - table[old_index]
            child_heur[5] = value5
            child_h = value0
            if value1 > child_h:
                child_h = value1
            if value2 > child_h:
                child_h = value2
            if value3 > child_h:
                child_h = value3
            if value4 > child_h:
                child_h = value4
            if value5 > child_h:
                child_h = value5
            best[child_key] = next_g
            nodes.append((child_key, nb, next_g, child_heur, child_index))
            child_f = next_g + child_h
            stack = buckets[child_f].get(next_g)
            if stack is None:
                buckets[child_f][next_g] = [len(nodes) - 1]
            else:
                stack.append(len(nodes) - 1)
            if next_g > g_ptr[child_f]:
                g_ptr[child_f] = next_g
            if child_f < cur_f:
                # The heuristic is not consistent, so a child can have
                # a smaller f than its parent; go back for it.
                cur_f = child_f
    raise RuntimeError("no solution found for a board")


def solve_all(boards):
    """Answers for a list of boards, in order.  Tables are unpacked
    only when some board is not already solved."""
    answers = [None] * len(boards)
    cache = {}
    tables = None
    tile_info = None
    for i, board in enumerate(boards):
        cached = cache.get(board)
        if cached is not None:
            answers[i] = cached
            continue
        if board == (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 0):
            answers[i] = 0
            cache[board] = 0
            continue
        if tables is None:
            tables, tile_info = load_tables()
        answer = solve(list(board), tables, tile_info)
        answers[i] = answer
        cache[board] = answer
    return answers


def main():
    input_dir = os.environ.get("MAKEFUN_INPUT_DIR") or "/input"
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    input_path = None
    if os.path.isdir(input_dir):
        for name in sorted(os.listdir(input_dir)):
            if name.endswith(".in"):
                input_path = os.path.join(input_dir, name)
                break
    if input_path is not None:
        with open(input_path, "r", encoding="utf-8") as handle:
            text = handle.read()
    else:
        text = sys.stdin.read()
    numbers = [int(word) for word in text.split()]
    boards = [
        tuple(numbers[i:i + 16]) for i in range(0, len(numbers) - 15, 16)
    ]
    output = "".join("%d\n" % answer for answer in solve_all(boards))
    if input_path is not None:
        stem = os.path.basename(input_path)[:-3]
        os.makedirs(output_dir, exist_ok=True)
        with open(os.path.join(output_dir, stem + ".out"), "w",
                  encoding="utf-8") as handle:
            handle.write(output)
    else:
        sys.stdout.write(output)


if __name__ == "__main__":
    main()

