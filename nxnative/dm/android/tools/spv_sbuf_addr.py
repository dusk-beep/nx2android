"""Storage buffers read and written through their 64-bit device address, for buffers above a device's storage buffer range.

Turnip on Adreno 6xx / 7xx limits a storage buffer's bound range to 128 MiB (tu_device.c max_storage_buffer_range_bytes), and a game that binds a larger
view gets whatever the driver makes of the words past the limit. a game on the Tonic engine binds views of 512 MiB and 138 MiB. As Eden does for such binds
(eden-emu PR 4787), the module then addresses the buffer with its device address, which has no range limit, instead of a storage buffer descriptor:

- the module's addressing model becomes PhysicalStorageBuffer64 (the extension does not allow the storage class under the Logical model), and it declares
  SPV_KHR_physical_storage_buffer with the Int64 and PhysicalStorageBufferAddresses capabilities;
- each storage buffer variable of the module becomes a 32-byte uniform block at the same set and binding,

      { u64 address; u64 size; u64 read_sink; u64 write_sink; }

  which the host fills per bind (gfx_vk_exec_descriptors.inc stage_set: the address of the bound range from the 256-byte boundary the shader counts
  from, and its size);
- each access through the variable becomes

      byte    = member offset + sum (index * stride)              (64-bit)
      valid   = byte + access size <= size
      pointer = convert_u_to_ptr (address + byte when valid, else the sink)

  and the load, store or atomic goes through that pointer. An access outside the bound range reads the read sink, a buffer nothing writes (so 0), or
  lands in the write sink; a binding with no buffer has size 0, so it reads 0 and its writes go nowhere, as the zero buffer's did.

The Vulkan rules for SPIR-V (the Vulkan environment's VUID-StandaloneSpirv-PhysicalStorageBuffer64-04708 and -06314) want an Aligned operand on every
load and store through such a pointer, a multiple of the size of the largest scalar the pointer reaches, and the address must then be that aligned
(VUID-RuntimeSpirv-PhysicalStorageBuffer64-06315). The translator lays a buffer out on 4-byte or 16-byte boundaries, so an access whose member offset
and strides are multiples of its component size gets Aligned with that size. A 64-bit scalar at an offset that is only a multiple of 4 is loaded and
stored as two 32-bit halves (each Aligned 4). An access that cannot promise either keeps the whole module on descriptors: so does any other use of a
storage buffer than the translator's forms (Ryujinx.Graphics.Shader CodeGen/Spirv Instructions.cs GetStoragePointer: one access chain of the member
index and the indices into a struct decorated BufferBlock, in the Uniform storage class, used by OpLoad, OpStore or an atomic). The module is then
returned as it is, with the reason. The address the host gives is aligned to 16 bytes or more on every driver met (it is a buffer's device address
plus a multiple of 256); the host reports one that is not.
"""
import math
import struct

OP_UNDEF, OP_NAME, OP_LINE, OP_EXTENSION, OP_EXT_INST, OP_CAPABILITY, OP_MEMORY_MODEL = 1, 5, 8, 10, 12, 17, 14
OP_TYPE_VOID, OP_TYPE_BOOL, OP_TYPE_INT, OP_TYPE_FLOAT, OP_TYPE_VECTOR, OP_TYPE_MATRIX = 19, 20, 21, 22, 23, 24
OP_TYPE_ARRAY, OP_TYPE_RUNTIME_ARRAY, OP_TYPE_STRUCT, OP_TYPE_FUNCTION, OP_TYPE_POINTER = 28, 29, 30, 33, 32
OP_CONSTANT, OP_FUNCTION, OP_FUNCTION_END, OP_VARIABLE = 43, 54, 56, 59
OP_LOAD, OP_STORE, OP_ACCESS_CHAIN, OP_IN_BOUNDS_ACCESS_CHAIN, OP_ARRAY_LENGTH = 61, 62, 65, 66, 68
OP_COPY_MEMORY, OP_COPY_MEMORY_SIZED, OP_COPY_OBJECT = 63, 64, 83   # (83, not a copy-memory form: OpPtrAccessChain 67 and OpArrayLength 68 sit between)
OP_DECORATE, OP_MEMBER_DECORATE, OP_DECORATION_GROUP, OP_GROUP_DECORATE = 71, 72, 74, 75
OP_VECTOR_SHUFFLE, OP_COMPOSITE_EXTRACT, OP_COMPOSITE_INSERT, OP_IMAGE_WRITE = 79, 81, 82, 99
OP_U_CONVERT, OP_CONVERT_U_TO_PTR, OP_BITCAST, OP_I_ADD, OP_I_MUL = 113, 120, 124, 128, 132
OP_SELECT, OP_U_LESS_THAN_EQUAL, OP_SHIFT_LEFT_LOGICAL = 169, 178, 196
OP_CONTROL_BARRIER, OP_MEMORY_BARRIER, OP_ATOMIC_LOAD, OP_ATOMIC_STORE = 224, 225, 227, 228
OP_LOOP_MERGE, OP_SELECTION_MERGE, OP_LABEL, OP_BRANCH, OP_BRANCH_CONDITIONAL, OP_SWITCH = 246, 247, 248, 249, 250, 251
OP_KILL, OP_RETURN, OP_RETURN_VALUE, OP_UNREACHABLE = 252, 253, 254, 255
DEC_BLOCK, DEC_BUFFER_BLOCK, DEC_ARRAY_STRIDE, DEC_MATRIX_STRIDE = 2, 3, 6, 7
DEC_NONWRITABLE, DEC_NONREADABLE, DEC_BINDING, DEC_DESCRIPTOR_SET, DEC_OFFSET = 24, 25, 33, 34, 35
SC_UNIFORM, SC_PHYSICAL = 2, 5349
AM_PHYSICAL = 5348             # PhysicalStorageBuffer64
CAP_INT64, CAP_PHYSICAL_STORAGE = 11, 5347
EXTENSION = b'SPV_KHR_physical_storage_buffer'
ATOMICS = range(227, 243)
BLOCK_MEMBERS = 4              # address, size, read sink, write sink: 8 bytes each
MAX_STRIDE_SUM = 1 << 31       # with it, no index sum can wrap a 64-bit byte offset
NO_RESULT = frozenset((OP_STORE, OP_IMAGE_WRITE, OP_ATOMIC_STORE, OP_CONTROL_BARRIER, OP_MEMORY_BARRIER, OP_KILL, OP_RETURN, OP_RETURN_VALUE,
                       OP_UNREACHABLE, OP_BRANCH, OP_BRANCH_CONDITIONAL, OP_SWITCH, OP_LOOP_MERGE, OP_SELECTION_MERGE, OP_FUNCTION_END))
ADRENO_RANGE = 128 << 20       # Turnip's storage buffer range on Adreno 6xx / 7xx


class Unsupported(Exception):
    """A use of a storage buffer this pass does not rewrite."""


def op(x):
    return x[0] & 0xffff


def literals(opc, n):
    """Word positions of an instruction that are literals, never ids"""
    if opc == OP_EXT_INST: return {4}
    if opc in (OP_ARRAY_LENGTH, OP_FUNCTION): return {3}
    if opc == OP_COMPOSITE_EXTRACT: return set(range(4, n))
    if opc in (OP_COMPOSITE_INSERT, OP_VECTOR_SHUFFLE): return set(range(5, n))
    if opc == OP_SWITCH: return {3} | set(range(5, n, 2))
    if opc == OP_LINE: return {2, 3}
    if opc in (OP_LOOP_MERGE, OP_SELECTION_MERGE, OP_COPY_MEMORY): return set(range(3, n))
    if opc == OP_COPY_MEMORY_SIZED: return set(range(4, n))
    if opc == OP_IMAGE_WRITE: return set(range(4, n))
    return set()


def string(words):
    return struct.pack(f'<{len(words)}I', *words).split(b'\0', 1)[0]


def words(text):
    """A literal string as SPIR-V words"""
    raw = text + b'\0'
    return list(struct.unpack(f'<{(len(raw) + 3) // 4}I', raw + b'\0' * (-len(raw) % 4)))


class Module:
    def __init__(self, data):
        if len(data) < 20 or len(data) % 4: raise ValueError('truncated SPIR-V module')
        w = struct.unpack(f'<{len(data) // 4}I', data)
        if w[0] != 0x07230203: raise ValueError('not a SPIR-V module')
        self.header, self.code, i = list(w[:5]), [], 5
        while i < len(w):
            n = w[i] >> 16
            if not n or i + n > len(w): raise ValueError(f'invalid SPIR-V instruction at word {i}')
            self.code.append(list(w[i:i + n])); i += n
        self.next_id = self.header[3]
        self.types, self.const, self.deco, self.member, self.defs = {}, {}, {}, {}, {}
        for x in self.code:
            opc = op(x)
            if 19 <= opc <= 39: self.types[x[1]] = x
            elif opc == OP_CONSTANT: self.const[x[2]] = (x[1], x[3] | (x[4] << 32 if len(x) > 4 else 0))
            elif opc == OP_DECORATE: self.deco.setdefault(x[1], {})[x[2]] = x[3:]
            elif opc == OP_MEMBER_DECORATE: self.member.setdefault((x[1], x[2]), {})[x[3]] = x[4:]
            elif opc not in (OP_DECORATE, OP_MEMBER_DECORATE, OP_DECORATION_GROUP, OP_GROUP_DECORATE) and opc not in NO_RESULT and len(x) >= 3 \
                    and (opc in (OP_UNDEF, OP_EXT_INST) or opc >= 41) and x[1] in self.types:
                self.defs[x[2]] = x   # an instruction with a result type: [opcode, type, ..., result]
        self.new_types, self.new_consts, self.declarations, self.annotations = {}, {}, [], []
        self.first_function = next((i for i, x in enumerate(self.code) if op(x) == OP_FUNCTION), len(self.code))

    def new(self):
        i = self.next_id; self.next_id += 1
        return i

    def ty(self, opc, *args):
        """The id of a type: the module's own when it has one"""
        key = (opc, args)
        if key not in self.new_types:
            found = next((t for t, x in self.types.items() if op(x) == opc and tuple(x[2:]) == args), None)
            if found is None:
                found = self.new(); self.declarations.append([(len(args) + 2 << 16) | opc, found, *args])
            self.new_types[key] = found
        return self.new_types[key]

    def constant(self, tid, value, width):
        """The id of an OpConstant of the type tid (a 64-bit type's literal is two words)"""
        key = (tid, value)
        if key not in self.new_consts:
            found = next((c for c, (t, v) in self.const.items() if t == tid and v == value), None)
            if found is None:
                found = self.new()
                self.declarations.append([(4 + (width > 32)) << 16 | OP_CONSTANT, tid, found, value & 0xffffffff] + ([value >> 32] if width > 32 else []))
            self.new_consts[key] = found
        return self.new_consts[key]

    def value(self, out, opc, *args, raw=(), result=None):
        """An instruction with a result, appended to the function body out: [opcode, result type, result, operands..., raw...]; result: the id an
        instruction this one replaces left behind"""
        i = self.new() if result is None else result
        out.append([(len(args) + len(raw) + 2 << 16) | opc, args[0], i, *args[1:], *raw])
        return i

    def index_type(self, i):
        """The type of an index operand: a constant's or an instruction's result type"""
        if i in self.const: return self.const[i][0]
        if i in self.defs: return self.defs[i][1]
        raise Unsupported('an index of a storage buffer access is not defined')

    def scalar_bytes(self, tid):
        """The bytes of a scalar or of a vector's component, when the type is one (else None)"""
        x = self.types.get(tid)
        if x is None: return None
        opc = op(x)
        if opc == OP_TYPE_BOOL: return 4
        if opc in (OP_TYPE_INT, OP_TYPE_FLOAT): return x[2] // 8
        if opc == OP_TYPE_VECTOR: return self.scalar_bytes(x[2])
        return None

    def indexed(self, tid):
        """What an index reaches in a type, and the bytes one index step moves: an array's element, a matrix' column or a vector's component"""
        x = self.types.get(tid)
        if x is None: raise Unsupported('an index into a storage buffer member of an unknown type')
        opc = op(x)
        if opc in (OP_TYPE_ARRAY, OP_TYPE_RUNTIME_ARRAY):
            stride = self.deco.get(x[1], {}).get(DEC_ARRAY_STRIDE)
            if stride: return x[2], stride[0]
        if opc == OP_TYPE_MATRIX:
            stride = self.deco.get(x[1], {}).get(DEC_MATRIX_STRIDE)
            if stride: return x[2], stride[0]
        if opc == OP_TYPE_VECTOR:
            width = self.scalar_bytes(x[2])
            if width: return x[2], width
        raise Unsupported(f'a storage buffer access indexing a type the pass does not measure (opcode {opc})')

    def extent(self, tid, depth=0):
        """The bytes a type declares: None for a runtime array, and for anything not measured (unbounded: converted whatever its size)"""
        x = self.types.get(tid)
        if x is None or depth > 32: return None
        opc = op(x)
        if opc in (OP_TYPE_INT, OP_TYPE_FLOAT): return x[2] // 8
        if opc == OP_TYPE_BOOL: return 4
        if opc == OP_TYPE_VECTOR:
            e = self.extent(x[2], depth + 1); return None if e is None else e * x[3]
        if opc == OP_TYPE_ARRAY:
            e, n = self.extent(x[2], depth + 1), self.const.get(x[3])
            if e is None or n is None: return None
            return n[1] * self.deco.get(x[1], {}).get(DEC_ARRAY_STRIDE, (e,))[0]
        if opc == OP_TYPE_STRUCT:
            total = 0
            for m in range(2, len(x)):
                off, e = self.member.get((x[1], m - 2), {}).get(DEC_OFFSET), self.extent(x[m], depth + 1)
                if off is None or e is None: return None
                total = max(total, off[0] + e)
            return total
        return None


def alignment(offset, strides):
    """The largest power of two that the member offset and every stride of an access are multiples of (all of them zero: any alignment)"""
    g = offset
    for s in strides: g = math.gcd(g, s)
    return 1 << 62 if g == 0 else g & -g


def access(m, buf, indices, pointee, sink, out):
    """Append one storage access's address to out and return the u64 to make its pointer of (the buffer's address plus the access's byte offset,
    or the sink's when the whole access is not inside the bound size), and the alignment its offset and strides prove"""
    st = buf[1]
    member = m.const.get(indices[0]) if indices else None
    if member is None: raise Unsupported('the member index of a storage buffer access is not a constant')
    if not 0 <= member[1] < len(st) - 2: raise Unsupported('the member index of a storage buffer access is outside the struct')
    offset = m.member.get((st[1], member[1]), {}).get(DEC_OFFSET, (0,))[0]
    cur, factors = st[2 + member[1]], []
    for k in indices[1:]:
        cur, stride = m.indexed(cur)
        factors.append((k, stride))
    if cur != pointee: raise Unsupported('a storage buffer access whose pointer is not the indexed element')
    width = m.scalar_bytes(pointee)
    if width is None: raise Unsupported('a storage buffer access to something other than a scalar or a vector')
    if sum(s for _, s in factors) > MAX_STRIDE_SUM: raise Unsupported('a storage buffer access whose index sum could overflow its byte offset')
    u64, u32 = m.ty(OP_TYPE_INT, 64, 0), m.ty(OP_TYPE_INT, 32, 0)
    byte = m.constant(u64, offset, 64)

    base, dyn = offset, []   # the offset the constant indices make, and the strides of the others
    for k, stride in factors:
        if k in m.const:
            c = (m.const[k][1] & 0xffffffff) * stride
            base += c
            if byte in m.const: byte = m.constant(u64, m.const[byte][1] + c, 64)   # a constant index: folded into the offset
            else: byte = m.value(out, OP_I_ADD, u64, byte, m.constant(u64, c, 64))
            continue
        dyn.append(stride)
        t = m.types.get(m.index_type(k))
        if t is None or op(t) != OP_TYPE_INT or t[2] != 32: raise Unsupported('an index of a storage buffer access is not a 32-bit integer')
        v = k if not t[3] else m.value(out, OP_BITCAST, u32, k)   # the index as its unsigned bits (the translator's indices are signed)
        v = m.value(out, OP_U_CONVERT, u64, v)
        shift = stride.bit_length() - 1
        v = m.value(out, OP_SHIFT_LEFT_LOGICAL if 1 << shift == stride else OP_I_MUL, u64, v,
                    m.constant(u64, shift if 1 << shift == stride else stride, 64))
        byte = m.value(out, OP_I_ADD, u64, byte, v)

    member_ptr = m.ty(OP_TYPE_POINTER, SC_UNIFORM, u64)

    def word(which):
        return m.value(out, OP_LOAD, u64, m.value(out, OP_ACCESS_CHAIN, member_ptr, buf[0], m.constant(u32, which, 32)))

    # the whole access must be inside the bound range: its last byte is byte + size - 1
    size = width * (m.types[pointee][3] if op(m.types[pointee]) == OP_TYPE_VECTOR else 1)
    end = m.value(out, OP_I_ADD, u64, byte, m.constant(u64, size, 64))
    valid = m.value(out, OP_U_LESS_THAN_EQUAL, m.ty(OP_TYPE_BOOL), end, word(1))
    address = word(0) if byte in m.const and m.const[byte][1] == 0 else m.value(out, OP_I_ADD, u64, word(0), byte)
    chosen = m.value(out, OP_SELECT, u64, valid, address, word(2 if sink == 'read' else 3))
    return chosen, alignment(base, dyn)


def halves(m, out, chosen, pointee, result=None, value=None):
    """A 64-bit scalar at an address aligned to 4 bytes only, as two 32-bit halves of it: loaded (result: the load's result id), or stored (value:
    the id of what is stored). Each half carries the Aligned operand the Vulkan rules ask for"""
    u32, u64 = m.ty(OP_TYPE_INT, 32, 0), m.ty(OP_TYPE_INT, 64, 0)
    half = m.ty(OP_TYPE_POINTER, SC_PHYSICAL, u32)
    aligned = (2, 4)   # the memory operands: the Aligned mask word, then its literal, the alignment
    p0 = m.value(out, OP_CONVERT_U_TO_PTR, half, chosen)
    p1 = m.value(out, OP_CONVERT_U_TO_PTR, half, m.value(out, OP_I_ADD, u64, chosen, m.constant(u64, 4, 64)))
    if result is not None:
        lo = m.value(out, OP_LOAD, u32, p0, raw=aligned)
        hi = m.value(out, OP_LOAD, u32, p1, raw=aligned)
        shifted = m.value(out, OP_SHIFT_LEFT_LOGICAL, u64, m.value(out, OP_U_CONVERT, u64, hi), m.constant(u64, 32, 64))
        low = m.value(out, OP_U_CONVERT, u64, lo)
        if pointee == u64: m.value(out, OP_I_ADD, u64, shifted, low, result=result)
        else: m.value(out, OP_BITCAST, pointee, m.value(out, OP_I_ADD, u64, shifted, low), result=result)
        return
    if pointee != u64: value = m.value(out, OP_BITCAST, u64, value)
    low = m.value(out, OP_U_CONVERT, u32, value)
    high = m.value(out, OP_U_CONVERT, u32, m.value(out, OP_SHIFT_LEFT_LOGICAL, u64, value, m.constant(u64, 32, 64)))
    out.append([5 << 16 | OP_STORE, p0, low, *aligned]); out.append([5 << 16 | OP_STORE, p1, high, *aligned])


def lower(data, want, min_bytes=0):
    """The module with the storage buffers of `want` ({(set, binding)}) addressed by device address: (bytes, the (set, binding)
    pairs converted, the pairs among them the module stores or atomically writes through, the reason none were converted). A
    storage buffer whose declared size is below min_bytes keeps its descriptor (a runtime array is not sized: converted)"""
    m = Module(data)
    bufs = {}   # variable id → its struct type: the storage buffers to convert
    for x in m.code[:m.first_function]:
        if op(x) != OP_VARIABLE or len(x) < 4 or x[3] != SC_UNIFORM: continue
        ptr = m.types.get(x[1])
        st = m.types.get(ptr[3]) if ptr and len(ptr) >= 4 else None
        if st is None or op(st) != OP_TYPE_STRUCT or DEC_BUFFER_BLOCK not in m.deco.get(st[1], {}): continue
        d = m.deco.get(x[2], {})
        if DEC_BINDING not in d or (d.get(DEC_DESCRIPTOR_SET, (0,))[0], d[DEC_BINDING][0]) not in want: continue
        extent = m.extent(st[1])
        if min_bytes and extent is not None and extent < min_bytes: continue
        bufs[x[2]] = st
    if not bufs: return data, set(), set(), None
    try:
        return _rewrite(m, bufs)
    except Unsupported as e:
        return data, set(), set(), str(e)


def _rewrite(m, bufs):
    chains, edits, written = {}, {}, set()   # chains: pointer id → (variable, indices, pointee); edits: instruction index → the instructions replacing it ([] drops it); written: the variables the module stores or atomically writes through (the binding metadata tells the host which ranges a submission can have written: gfx_vk_exec_descriptors.inc stage_set)
    for i in range(m.first_function, len(m.code)):
        x = m.code[i]; opc = op(x)
        if opc in (OP_ACCESS_CHAIN, OP_IN_BOUNDS_ACCESS_CHAIN) and len(x) >= 5 and x[3] in bufs:
            if x[2] in chains: raise Unsupported('two storage buffer access chains with one result id')
            chains[x[2]] = (x[3], x[4:], m.types[x[1]][3]); edits[i] = []; continue
        at = None
        if opc == OP_LOAD and len(x) == 4 and x[3] in chains: at, kind = 3, 'read'
        elif opc == OP_STORE and len(x) == 3 and x[1] in chains: at, kind = 1, 'write'
        elif opc in ATOMICS and len(x) >= 5 and x[1 if opc == OP_ATOMIC_STORE else 3] in chains:
            at, kind = (1, 'write') if opc == OP_ATOMIC_STORE else (3, 'read' if opc == OP_ATOMIC_LOAD else 'write')
        if at is not None:
            var, indices, pointee = chains[x[at]]
            if kind == 'write': written.add(var)
            out = []
            chosen, prov = access(m, (var, bufs[var]), indices, pointee, kind, out)
            width = m.scalar_bytes(pointee)
            if prov % width:
                # the Vulkan rules want Aligned to be a multiple of the value's size: a 64-bit scalar only 4-byte aligned goes as two 32-bit halves
                if opc in (OP_LOAD, OP_STORE) and width == 8 and op(m.types[pointee]) in (OP_TYPE_INT, OP_TYPE_FLOAT) and prov % 4 == 0:
                    if opc == OP_LOAD: halves(m, out, chosen, pointee, x[2], None)
                    else: halves(m, out, chosen, pointee, None, x[2])
                    edits[i] = out; continue
                raise Unsupported('a storage buffer access whose offset and strides cannot promise the alignment the Vulkan rules ask for')
            y = list(x)
            y[at] = m.value(out, OP_CONVERT_U_TO_PTR, m.ty(OP_TYPE_POINTER, SC_PHYSICAL, pointee), chosen)
            if opc in (OP_LOAD, OP_STORE): y[0] += 2 << 16; y += [2, width]   # the Aligned memory operands: the mask word, then the component size as its literal
            edits[i] = out + [y]; continue
        # any other mention of a storage buffer or of one of its pointers is not rewritten
        skip = literals(opc, len(x)) | (set() if opc in NO_RESULT else {2})
        for p in range(1, len(x)):
            if p not in skip and (x[p] in bufs or x[p] in chains):
                raise Unsupported(f'instruction {opc} uses a storage buffer or its pointer in a way this pass does not rewrite')
    u64 = m.ty(OP_TYPE_INT, 64, 0)
    block = m.ty(OP_TYPE_STRUCT, *([u64] * BLOCK_MEMBERS))
    block_ptr = m.ty(OP_TYPE_POINTER, SC_UNIFORM, block)
    m.annotations.append([3 << 16 | OP_DECORATE, block, DEC_BLOCK])
    m.annotations += [[5 << 16 | OP_MEMBER_DECORATE, block, k, DEC_OFFSET, 8 * k] for k in range(BLOCK_MEMBERS)]
    moved = []
    for i in range(m.first_function):
        x = m.code[i]
        if op(x) == OP_VARIABLE and x[2] in bufs:
            y = list(x); y[1] = block_ptr; moved.append(y); edits[i] = []
        elif op(x) == OP_DECORATE and x[1] in bufs and x[2] in (DEC_NONWRITABLE, DEC_NONREADABLE): edits[i] = []
    extra = [[2 << 16 | OP_CAPABILITY, c] for c in (CAP_INT64, CAP_PHYSICAL_STORAGE) if c not in {x[1] for x in m.code if op(x) == OP_CAPABILITY}]
    if not any(op(x) == OP_EXTENSION and string(x[1:]) == EXTENSION for x in m.code):
        extra.append([(len(words(EXTENSION)) + 1) << 16 | OP_EXTENSION, *words(EXTENSION)])
    after_caps = max((i for i, x in enumerate(m.code) if op(x) == OP_CAPABILITY), default=-1) + 1
    out, annotated, declared = list(m.header), False, False
    out[3] = m.next_id
    for i in range(len(m.code) + 1):
        # the new declarations go after every type, constant and variable of the module, so each of them is defined before it is used
        if i == m.first_function: out += [w for d in m.declarations + moved for w in d]; declared = True
        if i == len(m.code): break
        x = m.code[i]
        if i == after_caps: out += [w for e in extra for w in e]
        if not annotated and 19 <= op(x) <= 39: out += [w for a in m.annotations for w in a]; annotated = True
        if op(x) == OP_MEMORY_MODEL: x = [x[0], AM_PHYSICAL, x[2]]
        replacement = edits.get(i)
        out += x if replacement is None else [w for r in replacement for w in r]
    def pairs(vs): return {(m.deco[v].get(DEC_DESCRIPTOR_SET, (0,))[0], m.deco[v][DEC_BINDING][0]) for v in vs}
    return struct.pack(f'<{len(out)}I', *out), pairs(bufs), pairs(written), None
