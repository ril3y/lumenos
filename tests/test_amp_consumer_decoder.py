"""Offline semantic decoder regressions; fixture is reviewed worker instructions only."""
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/amp'))
import aarch64_dsp_consumer as dec
spec = importlib.util.spec_from_file_location('extract_amp', ROOT / 'scripts/amp/extract-amp-profile.py')
extractor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extractor)
VA = 0xffff800010f9dc2c
ROLES = {'woofers': 0xffff800011e6c556, 'tweeters': 0xffff800011e6b898}
CALLS = {'msleep': 0xffff80001018f788, 'snd_soc_component_write': 0xffff800010f933b0}
LAYOUT = {'client_pointer_offset': -192, 'component_pointer_offset': -208, 'completion_offset': 140}
RAW = bytes.fromhex((ROOT / 'tests/fixtures/tas5806-consumer.hex').read_text())


def replace(data, offset, word):
    return data[:offset] + struct.pack('<I', word) + data[offset + 4:]


def word(data, off): return struct.unpack_from('<I', data, off)[0]


def bound(data, n):
    shift = 1 if n >= 4096 and n % 4096 == 0 else 0
    imm = n // 4096 if shift else n
    for off in (0x70, 0xc4):
        data = replace(data, off, (word(data, off) & ~((4095 << 10) | (1 << 22))) | (imm << 10) | (shift << 22))
    return data


def insert(data, insertion, inserted_word):
    """Relocate this fixture's PC-relative branches around one inserted instruction."""
    out = bytearray()
    for off in range(0, len(data), 4):
        if off == insertion: out.extend(struct.pack('<I', inserted_word))
        w = word(data, off); op = dec.decode(w, VA + off)
        newpc = VA + off + (4 if off >= insertion else 0)
        if op[0] in ('b', 'call', 'bc'):
            target = op[2] if op[0] == 'bc' else op[1]
            if VA <= target < VA + len(data) and target - VA >= insertion: target += 4
            if op[0] == 'bc': w = (w & ~(0x7ffff << 5)) | ((((target - newpc) // 4) & 0x7ffff) << 5)
            else: w = (w & 0xfc000000) | (((target - newpc) // 4) & 0x3ffffff)
        out.extend(struct.pack('<I', w))
    return bytes(out)


class ConsumerTests(unittest.TestCase):
    def prove(self, data=RAW): return dec.prove(data, VA, ROLES, CALLS, LAYOUT)

    def test_baseline_and_decoded_3264(self):
        self.assertEqual(self.prove()['replay_bound'], 3262)
        for n in (2, 3264, 65536):
            self.assertEqual(self.prove(bound(RAW, n))['replay_bound'], n)

    def test_register_allocation(self):
        data = RAW
        for off in range(0, len(data), 4):
            w = word(data, off); op = dec.decode(w, VA + off)
            fields = []
            if op[0] in ('const', 'mov', 'addi', 'add', 'load', 'loadreg', 'store', 'pair'): fields.append(0)
            if op[0] in ('addi', 'add', 'load', 'loadreg', 'store', 'cmp'): fields.append(5)
            if op[0] in ('mov', 'add', 'loadreg'): fields.append(16)
            if op[0] == 'pair': fields.append(10)
            for shift in fields:
                r = (w >> shift) & 31
                if r in (21, 22): w = (w & ~(31 << shift)) | ((r + 2) << shift)
            data = replace(data, off, w)
        self.assertEqual(self.prove(data)['role_loops']['woofers']['index_register'], 23)

    def test_callsite_and_cfg_relocation(self):
        # Insert a supported NOP before each instruction and relocate all branches.
        data = bytearray()
        for off in range(0, len(RAW), 4):
            w = word(RAW, off); op = dec.decode(w, VA + off)
            newpc = VA + off * 2 + 4
            if op[0] in ('b', 'call'):
                target = op[1]
                if op[0] == 'b': target = VA + (target - VA) * 2
                w = (w & 0xfc000000) | (((target - newpc) // 4) & 0x3ffffff)
            elif op[0] == 'bc':
                target = VA + (op[2] - VA) * 2
                w = (w & ~(0x7ffff << 5)) | ((((target - newpc) // 4) & 0x7ffff) << 5)
            data.extend(struct.pack('<II', 0xd503201f, w))
        # Last inserted NOP precedes RET, so all bytes remain reachable.
        self.assertEqual(self.prove(bytes(data))['replay_bound'], 3262)

    def test_malicious_mutations(self):
        cases = {
            'self-loop': replace(RAW, 0x74, 0x54000001),
            'stride-zero': replace(RAW, 0x6c, word(RAW, 0x6c) & ~(4095 << 10)),
            'delay-to-write': replace(RAW, 0x58, 0x94000000 | (((CALLS['snd_soc_component_write'] - (VA + 0x58)) // 4) & 0x3ffffff)),
            'exit-before-body': replace(RAW, 0x40, 0x54000000 | (((0xcc - 0x40) // 4) << 5)),
            'role-swap': replace(RAW, 0x24, word(RAW, 0x24) ^ 1),
            'unknown': replace(RAW, 0x30, 0xffffffff),
            'odd-bound': bound(RAW, 3263),
            'zero-bound': bound(RAW, 0),
            'excessive-bound': bound(RAW, 69632),
        }
        for name, data in cases.items():
            with self.subTest(name=name), self.assertRaises(dec.DecodeError): self.prove(data)

    def test_mixed_opcode_induction_and_flags_and_sp(self):
        # Delay leaves x20 unused, but the next write needs its component pointer.
        corrupt_delay_component = insert(RAW, 0x5c, 0xaa1f03f4)  # mov x20,xzr
        with self.assertRaisesRegex(dec.DecodeError, 'cross-opcode'):
            self.prove(corrupt_delay_component)
        with self.assertRaisesRegex(dec.DecodeError, 'branch without comparison'):
            self.prove(replace(RAW, 0x38, 0xd503201f))
        with self.assertRaisesRegex(dec.DecodeError, 'SP arithmetic'):
            self.prove(replace(RAW, 0xc, 0x910083ff))  # add sp,sp,#32
        with self.assertRaisesRegex(dec.DecodeError, 'stack pair outside'):
            self.prove(replace(RAW, 0x4, 0xa9104ff4))  # stp x20,x19,[sp,#256]

    def test_derived_object_offsets(self):
        data = RAW
        for off, value in ((0x10, -160), (0x14, -176)):
            data = replace(data, off, (word(data, off) & ~(511 << 12)) | ((value & 511) << 12))
        data = replace(data, 0xd0, (word(data, 0xd0) & ~(4095 << 10)) | (144 << 10))
        self.assertEqual(self.prove(data)['object_fields'], {'client_pointer_offset': -160, 'component_pointer_offset': -176, 'completion_offset': 144})

    def test_coherent_extended_source_and_extent_refusal(self):
        base = 0xffff800010080000
        prof_path = ROOT / 'profiles/mirror-v1.1-tas5806.json'
        kernel = bytearray(0x1df0000)
        kernel[VA-base:VA-base+len(RAW)] = bound(RAW, 3264)
        symbols = {'tas5806_init_dsp_work': VA, 'consumer_end': VA + len(RAW), **CALLS,
                   'registers_tweeters': ROLES['tweeters'], 'registers_woofers': ROLES['woofers'],
                   'last_extent': ROLES['woofers'] + 3264}
        # Extend tweeters by two bytes by moving the following woofer symbol and
        # coherently rebuilding the woofer pointer in the consumer.
        symbols['registers_woofers'] += 2
        symbols['last_extent'] += 2
        ptr_add_off = VA-base+0x30
        old = struct.unpack_from('<I', kernel, ptr_add_off)[0]
        struct.pack_into('<I', kernel, ptr_add_off, old + (2 << 10))
        payload = b'\0\0' + b'\x78\x81' * 1630 + b'\x78\x80'
        self.assertEqual(len(payload), 3264)
        for name in ('registers_tweeters', 'registers_woofers'):
            off = symbols[name] - base
            kernel[off:off+len(payload)] = payload
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / 'source.bin'; source.write_bytes(kernel)
            with patch.object(extractor, 'parse_android', return_value={'kernel_offset': 0, 'kernel_size': len(kernel)}), patch.object(extractor, 'verify_image'), patch.object(extractor, 'recover_symbols', return_value=(symbols, base, {})):
                manifest = extractor.extract(source, prof_path, Path(work) / 'good')
                self.assertEqual(manifest['roles']['tweeters']['replay_bytes'], 3264)
                self.assertEqual((Path(manifest['_published_to']) / 'tas5805m_dsp_tweeters.bin').read_bytes()[-2:], b'\x78\x80')
                symbols['intruding_symbol'] = symbols['registers_tweeters'] + 3262
                with self.assertRaisesRegex(extractor.Unsupported, 'source symbol extent'):
                    extractor.extract(source, prof_path, Path(work) / 'short')
                del symbols['intruding_symbol']
                symbols['registers_woofers'] = symbols['registers_tweeters'] + 2
                # Pointer binding fails before overlapping source ranges can emit.
                with self.assertRaises(extractor.Unsupported): extractor.extract(source, prof_path, Path(work) / 'overlap')

    def test_symbol_extent_and_grammar(self):
        self.assertEqual(extractor.symbol_extent({'table': 10, 'next': 14}, 'table', 0, 20), (10, 14))
        duplicate_names = extractor.SymbolMap({'table': 10, 'duplicate': 18})
        duplicate_names.all_addresses = {10, 12, 18}
        self.assertEqual(extractor.symbol_extent(duplicate_names, 'table', 0, 20), (10, 12))
        with self.assertRaises(extractor.Unsupported): extractor.symbol_extent({'table': 10}, 'table', 0, 20)
        prof = json.loads((ROOT / 'profiles/mirror-v1.1-tas5806.json').read_text())
        original = b'\0\0\x7f\0\x78\x80'
        retuned = b'\0\0\x7f\0\x78\x81'
        for payload in (original, retuned): self.assertEqual(extractor.check_grammar(payload, prof)['register_write_records'], 3)


class SecondConsumerTests(unittest.TestCase):
    def setUp(self):
        self.data = bytes.fromhex((ROOT / 'tests/fixtures/tas5806-consumer-second.hex').read_text())
        f = json.loads((ROOT / 'tests/fixtures/tas5806-consumer-second.json').read_text())
        self.address = int(f['address'],16)
        self.roles = {n:int(a,16) for n,a in f['roles'].items()}
        self.callees = {n:int(a,16) for n,a in f['callees'].items()}
        self.context = {k:{int(a,16):n for n,a in f[k].items()} for k in ('tail_callees','globals')}
        self.context['strings'] = {0xffff80001181031f:'fault_irq_%x',0xffff80001181032c:'Request IRQ%d err: %d\n'}

    def prove(self,data=None):
        return dec.prove(self.data if data is None else data,self.address,self.roles,self.callees,{},self.context)

    def test_real_3264_consumer_with_stack_guard_and_peripheral_tail(self):
        proof = self.prove()
        self.assertEqual(proof['replay_bound'],3264)
        self.assertEqual(proof['function_length'],400)
        self.assertEqual(set(proof['tail_call_sites'].values()),set(self.context['tail_callees'].values()))
        self.assertEqual(proof['object_fields']['completion_offset'],140)

    def test_stack_arithmetic_and_memory_are_bounded(self):
        for name,data in {
            'unaligned':replace(self.data,0,0xd10023ff),  # sub sp,sp,#8
            'oversize':replace(self.data,0,0xd11043ff),  # sub sp,sp,#1040
            'unbalanced':replace(self.data,0x168,0x910143ff), # add sp,sp,#80
            'body-adjustment':replace(self.data,0x58,0xd10043ff),
            '32-bit-pointer':replace(self.data,0xdc,0x2a1303e8),
        }.items():
            with self.subTest(name=name), self.assertRaises(dec.DecodeError): self.prove(data)

    def test_tail_cannot_reenter_consumer_or_write_coefficients(self):
        def branch(off,target): return 0x14000000 | (((target-off)//4)&0x3ffffff)
        # Re-entry through the peripheral error-reporting path is also forbidden.
        mutations = {'reentry':replace(self.data,0x188,branch(0x188,0x44)),
                     'tail-cycle':replace(self.data,0x188,branch(0x188,0x188)),
                     'table-write':replace(self.data,0xe4,0x390002d5),
                     'format-into-table':replace(self.data,0xf4,0xaa1603e0),
                     'queue-table-pointer':replace(self.data,0x138,0xaa1603e2)} # strb w21,[x22]
        off=0xf8; target=self.callees['snd_soc_component_write']
        mutations['extra-component-write']=replace(self.data,off,0x94000000|(((target-self.address-off)//4)&0x3ffffff))
        for name,data in mutations.items():
            with self.subTest(name=name), self.assertRaises(dec.DecodeError): self.prove(data)


if __name__ == '__main__': unittest.main()
