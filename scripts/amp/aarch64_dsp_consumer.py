"""Conservative, offline AArch64 TAS5806 worker verifier (no target execution).

Only the instruction subset below is supported. Every opcode/role path is checked
with symbolic payload values and an induction variable. A bounded post-loop CFG
check permits resolved non-DSP services without qualifying their runtime behavior.
No tail path may re-enter replay, access table memory, or call the DSP writer.
"""
import hashlib
import struct


class DecodeError(ValueError):
    pass


def signed(n, bits):
    return n - (1 << bits) if n & (1 << (bits - 1)) else n


def decode(w, pc):
    rd, rn, rm = w & 31, (w >> 5) & 31, (w >> 16) & 31
    if w == 0xd503201f: return ('nop',)
    if w == 0xd65f03c0: return ('ret',)
    if w & 0x9f000000 == 0x90000000:
        return ('const', rd, (pc & ~4095) + (signed(((w >> 5) & 0x7ffff) * 4 + ((w >> 29) & 3), 21) << 12))
    if w & 0xff800000 in (0x91000000, 0xd1000000) and rd == 31:
        if rn != 31: raise DecodeError('unsupported SP arithmetic source')
        amount = ((w >> 10) & 4095) << (12 if w & (1 << 22) else 0)
        return ('sp_adjust', -amount if w & (1 << 30) else amount)
    if w & 0xff800000 == 0x91000000:
        return ('addi', rd, rn, ((w >> 10) & 4095) << (12 if w & (1 << 22) else 0))
    if w & 0xffe0fc00 == 0x8b000000: return ('add', rd, rn, rm)
    if w & 0xffe0ffe0 == 0xaa0003e0: return ('mov', rd, rm)
    if w & 0xffe0ffe0 == 0x2a0003e0: return ('mov32', rd, rm)
    if w & 0xffe0fc1f == 0xeb00001f: return ('cmpreg', rn, rm)
    if w & 0x7e000000 == 0x34000000: return ('cb', rd, bool(w & (1 << 24)), pc + 4 * signed((w >> 5) & 0x7ffff, 19))
    if w & 0x7f80001f == 0x7100001f:
        return ('cmp', rn, ((w >> 10) & 4095) << (12 if w & (1 << 22) else 0), 64 if w & (1 << 31) else 32)
    if w & 0xff000010 == 0x54000000:
        if w & 15 not in (0, 1): raise DecodeError('unsupported condition')
        return ('bc', w & 15, pc + 4 * signed((w >> 5) & 0x7ffff, 19))
    if w & 0xfc000000 == 0x14000000: return ('b', pc + 4 * signed(w & 0x3ffffff, 26))
    if w & 0xfc000000 == 0x94000000: return ('call', pc + 4 * signed(w & 0x3ffffff, 26))
    if w & 0xffe00c00 == 0xf8400000: return ('load', rd, rn, signed((w >> 12) & 511, 9), 8)
    if w & 0xffe00c00 == 0xf8400c00:
        if rd == rn: raise DecodeError('overlapping pre-index load')
        return ('loadpre', rd, rn, signed((w >> 12) & 511, 9), 8)
    if w & 0xffc00000 in (0x79400000, 0x39400000, 0xf9400000, 0xb9400000):
        size = {0x79400000:2, 0x39400000:1, 0xf9400000:8, 0xb9400000:4}[w & 0xffc00000]
        return ('load', rd, rn, ((w >> 10) & 4095) * size, size)
    if w & 0xffe0fc00 == 0x38606800: return ('loadreg', rd, rn, rm)
    if w & 0xffc00000 == 0x39000000: return ('store', rd, rn, (w >> 10) & 4095)
    if w & 0xffc00000 == 0xf9000000: return ('store64', rd, rn, ((w >> 10) & 4095) * 8)
    if w & 0xffffffe0 == 0x321803e0: return ('const', rd, 256)
    if w & 0xffffffe0 == 0x320003e0: return ('const', rd, 1)  # ORR w8,wzr,#1
    # MOVZ is also a supported way to materialize zero/one constants.
    if w & 0x7f800000 == 0x52800000:
        if not w & (1 << 31) and ((w >> 21) & 3) >= 2:
            raise DecodeError('reserved 32-bit MOVZ shift')
        return ('const', rd, ((w >> 5) & 65535) << (16 * ((w >> 21) & 3)))
    if w & 0xffc00000 in (0xa9800000, 0xa9000000, 0xa9400000, 0xa8c00000):
        if rn != 31: raise DecodeError('pair operation outside stack')
        if w & 0xffc00000 in (0xa9400000, 0xa8c00000) and rd == ((w >> 10) & 31):
            raise DecodeError('unpredictable overlapping pair load')
        return ('pair', w & 0xffc00000, rd, (w >> 10) & 31, signed((w >> 15) & 127, 7) * 8)
    raise DecodeError(f'unsupported instruction {w:#010x} at {pc:#x}')


def plus(a, b):
    if isinstance(a, int) and isinstance(b, int): return a + b
    if isinstance(b, tuple) and isinstance(a, int): a, b = b, a
    if isinstance(a, tuple) and isinstance(b, int):
        if a[0] in ('work', 'index', 'stack'): return (a[0], a[1] + b)
        if a[0] == 'table': return ('table', a[1], a[2] + b)
        if a[0] == 'field': return ('field_address', a[1], b)
    raise DecodeError(f'unsupported address arithmetic {a!r} + {b!r}')


def prove_tail(ins, entry, registers, frame, stack_pointer, consumer_nodes, context, policy):
    """Check every finite post-consumption path; never execute or qualify callees.

    Calls are limited to resolved non-DSP kernel services. Memory origins remain
    bounded work fields, the local frame, or explicitly named read-only globals.
    A terminal stack-check failure is an allowed CFG exit, not a replay success.
    """
    todo = [(entry, registers, frame, stack_pointer, frozenset(), None)]
    observed, calls, completions = set(), {}, set()
    budget = 0
    while todo:
        pc, regs, stack, sp, visited, completion = todo.pop()
        while True:
            budget += 1
            if budget > 2048: raise DecodeError('tail CFG budget exceeded')
            if pc in consumer_nodes: raise DecodeError('tail re-enters coefficient consumer')
            if pc not in ins or pc in visited: raise DecodeError('tail branch outside function or cyclic')
            visited = visited | {pc}; observed.add(pc)
            op = ins[pc]; tag = op[0]; nxt = pc + 4
            def get(r): return 0 if r == 31 else regs[r]
            def origin(r): return ('stack', sp) if r == 31 else get(r)
            def read(addr, size):
                if isinstance(addr, tuple) and addr[0] == 'stack':
                    if size != 8 or addr[1] not in stack or not sp <= addr[1] <= -8: raise DecodeError('unproven tail stack load')
                    return stack[addr[1]]
                if isinstance(addr, tuple) and addr[0] == 'work' and -4096 <= addr[1] <= 4095:
                    if size == 8 and addr[1] % 8 == 0: return ('field', addr[1])
                    if size in (1, 2, 4): return ('scalar_field', addr[1], size)
                if isinstance(addr, tuple) and addr[0] == 'field_address' and size in (2, 8) and 0 <= addr[2] <= 4095:
                    return ('object_member', addr[1], addr[2], size)
                if isinstance(addr, int) and size == 8 and addr in context.get('globals', {}): return ('global', context['globals'][addr])
                raise DecodeError('tail accesses unproven memory or coefficient table')
            if tag == 'nop': pass
            elif tag == 'const': regs[op[1]] = op[2]
            elif tag in ('mov', 'mov32'):
                val = get(op[2])
                regs[op[1]] = val if tag == 'mov' else val & 0xffffffff if isinstance(val, int) else ('truncated32', val)
            elif tag == 'addi': regs[op[1]] = plus(origin(op[2]), op[3])
            elif tag == 'sp_adjust':
                if op[1] <= 0: raise DecodeError('tail SP allocation unsupported')
                sp += op[1]
                if sp % 16 or not -1024 <= sp <= 0: raise DecodeError('tail SP restoration invalid')
            elif tag == 'load': regs[op[1]] = read(plus(origin(op[2]), op[3]), op[4])
            elif tag in ('store', 'store64'):
                addr = plus(origin(op[2]), op[3]); size = 1 if tag == 'store' else 8
                if isinstance(addr, tuple) and addr[0] == 'stack':
                    if size != 8 or addr[1] % 8 or not sp <= addr[1] or addr[1] + size > 0: raise DecodeError('tail stack store outside aligned frame')
                    stack[addr[1]] = get(op[1])
                elif isinstance(addr, tuple) and addr[0] == 'work' and size == 1 and get(op[1]) == 1 and policy.get('completion_min_offset', 0) <= addr[1] <= policy.get('completion_max_offset', 4095):
                    if completion is None: completion = addr[1]
                else: raise DecodeError('tail writes unproven memory or coefficient table')
            elif tag == 'pair':
                _, mode, r1, r2, off = op
                if mode not in (0xa9400000, 0xa8c00000): raise DecodeError('tail pair store unsupported')
                slot = sp if mode == 0xa8c00000 else sp + off
                if sp % 16 or not sp <= slot or slot + 16 > 0 or slot not in stack or slot + 8 not in stack: raise DecodeError('tail stack pair outside allocated frame')
                regs[r1], regs[r2] = stack[slot], stack[slot + 8]
                if mode == 0xa8c00000: sp += off
                if sp % 16 or not -1024 <= sp <= 0: raise DecodeError('tail stack extent')
            elif tag in ('cmp', 'cmpreg'): pass  # both branch outcomes below are checked
            elif tag in ('bc', 'cb'):
                target = op[2] if tag == 'bc' else op[3]
                todo.append((target, dict(regs), dict(stack), sp, visited, completion))
            elif tag == 'b': nxt = op[1]
            elif tag == 'call':
                name = context.get('tail_callees', {}).get(op[1])
                if name is None: raise DecodeError('unapproved call after coefficient consumption')
                if sp % 16: raise DecodeError('unaligned tail call stack')
                # Known services can write through their arguments. Keep those
                # destinations inside the frame/work object, never DSP tables.
                def typed(v, kind): return isinstance(v, tuple) and v[0] == kind
                def cstring(v):
                    if not isinstance(v, int) or any(a <= v < b for a,b in context.get('tables', ())): raise DecodeError('tail string points at unproven memory')
                    if v in context.get('strings', {}): return context['strings'][v]
                    image = context.get('kernel')
                    if image is None: raise DecodeError('tail string source unavailable')
                    image_base, data = image; off = v - image_base
                    if not 0 <= off < len(data): raise DecodeError('tail string outside source')
                    raw = data[off:off+256]; end = raw.find(b'\0')
                    if end < 0: raise DecodeError('tail string is not bounded')
                    try: return raw[:end].decode('ascii')
                    except UnicodeDecodeError: raise DecodeError('tail string encoding unsupported')
                if name == 'sprintf':
                    destination, fmt = get(0), cstring(get(1))
                    if not typed(destination, 'stack') or not sp <= destination[1] < 0 or fmt.count('%x') != 1 or '%' in fmt.replace('%x',''): raise DecodeError('unproven bounded tail formatting')
                    # The proven client-address operand is a two-digit byte.
                    if not (typed(get(2), 'object_member') and get(2)[2:] == (2,2)): raise DecodeError('tail format argument is not client address')
                    end = destination[1] + len(fmt) + 1
                    if end > 0 or any(destination[1] < slot+8 and end > slot for slot in stack): raise DecodeError('tail format overlaps saved frame')
                elif name == 'request_threaded_irq':
                    if not typed(get(0),'scalar_field') or not isinstance(get(1),int) or get(1) in ins or get(2) != 0 or not isinstance(get(3),int) or not typed(get(4),'stack') or not typed(get(5),'work'): raise DecodeError('unproven IRQ tail argument origins')
                    if any(a <= get(1) < b for a,b in context.get('tables', ())): raise DecodeError('IRQ callback points into coefficient table')
                elif name == 'gpiod_get_value':
                    if not typed(get(0),'field'): raise DecodeError('unproven GPIO tail pointer')
                elif name == 'queue_delayed_work_on':
                    if not isinstance(get(0),int) or get(1) != ('global','system_wq') or not typed(get(2),'work') or not -4096 <= get(2)[1] <= 4095 or not isinstance(get(3),int): raise DecodeError('unproven workqueue tail argument origins')
                elif name == '_dev_err':
                    if not typed(get(0),'object_member'): raise DecodeError('unproven logging tail device')
                    cstring(get(1))
                calls[pc] = name
                if name == '__stack_chk_fail':
                    if completion is None: raise DecodeError('stack-check exit before completion')
                    completions.add(completion); break
                for r in list(range(19)) + [30]: regs[r] = ('tail_call_result', r)
            elif tag == 'ret':
                if completion is None or sp != 0 or any(regs[r] != ('saved', r) for r in range(19, 31)): raise DecodeError('tail exit missing completion or ABI restoration')
                completions.add(completion); break
            else: raise DecodeError(f'unsupported tail instruction {tag}')
            pc = nxt
    if len(completions) != 1: raise DecodeError('tail completion field ambiguous')
    return observed, calls, completions.pop()


def prove(func, address, role_addresses, callees, layout, context=None):
    context = context or {}
    if not func or len(func) % 4 or len(func) > 4096: raise DecodeError('invalid consumer extent')
    ins = {address + p: decode(w[0], address + p) for p, w in zip(range(0, len(func), 4), struct.iter_unpack('<I', func))}
    all_seen, proofs, callsites = set(), {}, {}
    field_proof = None
    tail_cases = []
    tail_calls = {}
    for role, table in role_addresses.items():
        summary = None
        induction_cases = []
        for opcode in range(256):
            regs = {r: ('saved', r) for r in range(31)}
            regs[0] = ('work', 0)
            sp, stack, flags, pc = 0, {}, None, address
            seen, head, idxreg, bound, calls, complete, closed, phase = set(), None, None, None, [], 0, False, 'setup'
            incoming, written, live = {}, set(), set()
            incoming_stack, incoming_sp = {}, None
            fields = {}
            def get(r):
                if phase == 'body' and r != 31 and r not in written: live.add(r)
                return 0 if r == 31 else regs[r]
            def read(addr, size):
                nonlocal head, idxreg, phase
                if isinstance(addr, tuple) and addr[0] == 'work' and size == 8 and layout.get('pointer_field_min_offset', -4096) <= addr[1] <= layout.get('pointer_field_max_offset', 4095) and addr[1] % layout.get('pointer_field_alignment', 8) == 0:
                    return ('field', addr[1])
                if isinstance(addr, tuple) and addr[0] == 'field_address' and addr[2] == 2 and size == 2:
                    fields['client_pointer_offset'] = addr[1]
                    return ('client_addr', 0x2f if role == 'woofers' else 0x2c)
                if isinstance(addr, tuple) and addr[0] == 'table' and size == 1 and addr[1] == table:
                    if phase != 'body': raise DecodeError('table read outside productive body')
                    if addr[2] == 0: return opcode
                    if addr[2] == 1: return ('value',)
                if isinstance(addr, int) and size == 8 and addr in context.get('globals', {}):
                    return ('global', context['globals'][addr])
                raise DecodeError(f'unproven load {addr!r}/{size}')
            for steps in range(1024):
                if phase == 'exit':
                    tail_cases.append((pc, dict(regs), dict(stack), sp, dict(fields)))
                    if field_proof is None: field_proof = dict(fields)
                    for key, value in fields.items():
                        if field_proof.get(key) != value: raise DecodeError('object field provenance differs across opcode/role paths')
                    item = (head - address, idxreg, bound)
                    if summary is not None and summary != item: raise DecodeError('inconsistent opcode loop')
                    summary = item
                    break
                if pc not in ins or pc in seen: raise DecodeError('out-of-function branch or nonproductive cycle')
                seen.add(pc); all_seen.add(pc)
                op = ins[pc]; nxt = pc + 4
                tag = op[0]
                if tag == 'nop': pass
                elif tag == 'sp_adjust':
                    delta = op[1]
                    if phase == 'body' or (phase == 'setup' and delta >= 0) or (phase == 'exit' and delta <= 0):
                        raise DecodeError('unsupported SP arithmetic phase/sign')
                    sp += delta
                    if sp % 16 or not -1024 <= sp <= 0:
                        raise DecodeError('unaligned or out-of-frame SP arithmetic')
                elif tag == 'const': regs[op[1]] = op[2]
                elif tag == 'mov': regs[op[1]] = get(op[2])
                elif tag == 'addi':
                    _, rd, rn, imm = op
                    v = ('stack', sp) if rn == 31 else get(rn)
                    regs[rd] = plus(v, imm)
                elif tag == 'add':
                    a, b = get(op[2]), get(op[3])
                    if isinstance(a, int) and isinstance(b, tuple) and b[0] == 'index': regs[op[1]] = ('table', a, b[1])
                    else: regs[op[1]] = plus(a, b)
                elif tag in ('load', 'loadpre'):
                    _, rd, rn, off, size = op
                    src = ('stack', sp) if rn == 31 else get(rn)
                    addr = plus(src, off)
                    regs[rd] = read(addr, size)
                    if tag == 'loadpre': regs[rn] = addr
                elif tag == 'store64':
                    _, rt, rn, off = op
                    if phase != 'setup' or rn != 31 or get(rt) != ('global', '__stack_chk_guard') or not sp <= sp + off <= -8:
                        raise DecodeError('unsupported prologue stack store')
                    stack[sp + off] = get(rt)
                elif tag == 'loadreg':
                    _, rd, rn, rm = op
                    if phase == 'setup':
                        if get(rn) != table or get(rm) != 0: raise DecodeError('role pointer or initial index mismatch')
                        head, idxreg, phase = pc, rm, 'body'
                        regs[rm] = ('index', 0)
                        incoming = dict(regs)
                        incoming_stack, incoming_sp, flags = dict(stack), sp, None
                    if not isinstance(get(rn), int) or not isinstance(get(rm), tuple) or get(rm)[0] != 'index': raise DecodeError('unproven indexed table load')
                    regs[rd] = read(('table', get(rn), get(rm)[1]), 1)
                elif tag == 'cmp': flags = (get(op[1]), op[2], op[3])
                elif tag == 'bc':
                    if flags is None: raise DecodeError('branch without comparison')
                    a, b, width = flags; cond, target = op[1:]
                    if isinstance(a, int): a &= (1 << width) - 1
                    if isinstance(a, tuple) and a[0] == 'client_addr':
                        if phase != 'setup' or b != 0x2f: raise DecodeError('unproven client role comparison')
                        a = a[1]
                    if isinstance(a, tuple) and a[0] == 'index':
                        if closed or a != ('index', 2) or cond != 1 or not (target <= head and target in seen and all(ins.get(p) == ('nop',) for p in range(target, head, 4))) or not 2 <= b <= 65536 or b % 2:
                            raise DecodeError('unproven productive loop / bound')
                        if stack != incoming_stack or sp != incoming_sp:
                            raise DecodeError('loop stack state not invariant')
                        induction_cases.append((dict(incoming), dict(regs), set(live), idxreg))
                        for r in live:
                            expected = ('index', 2) if r == idxreg else incoming[r]
                            if regs[r] != expected: raise DecodeError('loop-carried value not invariant')
                        bound, closed, phase = b, True, 'exit'
                        if calls != ([('msleep', ('value',))] if opcode == 254 else [] if opcode in (253, 255) else [('snd_soc_component_write', ('field', fields.get('component_pointer_offset')), opcode, ('value',))]):
                            raise DecodeError('opcode path has wrong calls/arguments')
                    else:
                        if not isinstance(a, int): raise DecodeError('unproven comparison')
                        if (a == b) == (cond == 0): nxt = target
                elif tag == 'b': nxt = op[1]
                elif tag == 'call':
                    if phase != 'body': raise DecodeError('call outside iteration')
                    if sp % 16: raise DecodeError('unaligned call stack')
                    names = [n for n, a in callees.items() if a == op[1]]
                    if len(names) != 1: raise DecodeError('unresolved or ambiguous call')
                    name = names[0]
                    args = (get(0),) if name == 'msleep' else (get(0), get(1), get(2))
                    if name == 'snd_soc_component_write':
                        if not isinstance(args[0], tuple) or args[0][0] != 'field' or args[0][1] == fields.get('client_pointer_offset'):
                            raise DecodeError('unproven component field provenance')
                        fields['component_pointer_offset'] = args[0][1]
                    calls.append((name, *args)); callsites[hex(pc - address)] = name
                    for r in list(range(19)) + [30]: regs[r] = ('clobbered', r)
                    flags = None
                elif tag == 'store':
                    destination = plus(get(op[2]), op[3])
                    if phase != 'exit' or not isinstance(destination, tuple) or destination[0] != 'work' or not layout.get('completion_min_offset', 0) <= destination[1] <= layout.get('completion_max_offset', 4095) or get(op[1]) != 1:
                        raise DecodeError('unexpected memory store')
                    fields['completion_offset'] = destination[1]
                    complete += 1
                elif tag == 'pair':
                    _, mode, r1, r2, off = op
                    if mode == 0xa9800000: sp += off
                    slot = sp if mode in (0xa9800000, 0xa8c00000) else sp + off
                    if sp % 16 or not sp <= slot or slot + 16 > 0:
                        raise DecodeError('stack pair outside allocated aligned frame')
                    if mode in (0xa9800000, 0xa9000000): stack[slot], stack[slot + 8] = get(r1), get(r2)
                    else:
                        if slot not in stack or slot + 8 not in stack: raise DecodeError('unmatched stack restore')
                        regs[r1], regs[r2] = stack[slot], stack[slot + 8]
                    if mode == 0xa8c00000: sp += off
                    if not -1024 <= sp <= 0: raise DecodeError('stack extent')
                elif tag in ('mov32', 'cmpreg', 'cb'):
                    raise DecodeError('unsupported non-DSP instruction before loop exit')
                elif tag == 'ret':
                    raise DecodeError('early exit before productive replay')
                if phase == 'body':
                    if tag in ('const', 'mov', 'addi', 'add', 'load', 'loadreg'): written.add(op[1])
                    elif tag == 'call': written.update(list(range(19)) + [30])
                pc = nxt
            else: raise DecodeError('consumer execution budget exceeded')
        shared_live = set().union(*(case[2] for case in induction_cases))
        for before, after, _, induction_reg in induction_cases:
            for r in shared_live:
                expected = ('index', 2) if r == induction_reg else before[r]
                if after[r] != expected:
                    raise DecodeError('cross-opcode loop-carried value not invariant')
        proofs[role] = {'loop_header': hex(summary[0]), 'index_register': summary[1], 'replay_bound': summary[2]}
    consumer_nodes = set(all_seen)
    tail_context = dict(context, tables=[(a,a+next(iter(proofs.values()))['replay_bound']) for a in role_addresses.values()])
    for pc, registers, frame, stack_pointer, fields in tail_cases:
        nodes, calls, completion = prove_tail(ins, pc, registers, frame, stack_pointer, consumer_nodes, tail_context, layout)
        all_seen.update(nodes); tail_calls.update(calls)
        if 'completion_offset' in field_proof and field_proof['completion_offset'] != completion:
            raise DecodeError('completion field differs across paths')
        field_proof['completion_offset'] = completion
        for key in ('client_pointer_offset', 'component_pointer_offset'):
            if field_proof[key] <= completion < field_proof[key] + 8: raise DecodeError('completion store overlaps pointer field')
    if set(ins) != all_seen: raise DecodeError('unreachable consumer instructions')
    bounds = {p['replay_bound'] for p in proofs.values()}
    if len(bounds) != 1: raise DecodeError('role replay bounds differ')
    return {'decoder': 'bounded-aarch64-semantic-v1', 'function_length': len(func),
            'function_fingerprint_sha256': hashlib.sha256(func).hexdigest(),
            'role_binding': {r: hex(a) for r, a in role_addresses.items()},
            'replay_bound': bounds.pop(), 'stride': 2, 'role_loops': proofs,
            'call_sites': callsites, 'tail_scope': 'bounded non-DSP CFG; no runtime or electrical qualification', 'tail_call_sites': {hex(p-address): n for p,n in tail_calls.items()}, 'object_fields': field_proof, 'opcode_paths_verified_per_role': 256}
