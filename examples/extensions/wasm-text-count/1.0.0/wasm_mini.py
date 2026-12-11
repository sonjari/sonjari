"""표준 라이브러리만 쓰는 아주 작은 WebAssembly 해석기 — 견본용(정수 연산 일부만).

Wasm 의 경계는 「가져오기(import)로 열어 준 것만」이다. 이 해석기는 가져오기를 하나도 주지 않는다:
가져오기 절이 있는 모듈은 읽기 단계에서 거절하므로, 모듈 안 코드는 자기 메모리와 정수 계산 말고는 닿을 곳이 없다.
연료(fuel) 상한을 넘으면 멈춘다(끝나지 않는 고리 막기).

지원 명령: block · loop · br · br_if · end · return · local.get/set/tee · i32.const · i32.load8_u ·
i32.add/sub/mul/and/or/xor · i32.eq/ne/eqz/lt_u/gt_u/le_u/ge_u · drop. 이 밖의 명령은 읽기 단계에서 거절한다.
실제 확장에서 넓은 명령이 필요하면 wasmtime 같은 정식 런타임을 쓴다(손자리 가두개 런타임에는 아직 없음).
"""
from __future__ import annotations

PAGE = 65536
MASK = 0xFFFFFFFF
NO_IMM = {0x0B: "end", 0x0F: "return", 0x1A: "drop", 0x45: "i32.eqz", 0x46: "i32.eq", 0x47: "i32.ne",
          0x49: "i32.lt_u", 0x4B: "i32.gt_u", 0x4D: "i32.le_u", 0x4F: "i32.ge_u", 0x6A: "i32.add",
          0x6B: "i32.sub", 0x6C: "i32.mul", 0x71: "i32.and", 0x72: "i32.or", 0x73: "i32.xor"}
BINARY = {
    "i32.add": lambda a, b: (a + b) & MASK, "i32.sub": lambda a, b: (a - b) & MASK,
    "i32.mul": lambda a, b: (a * b) & MASK, "i32.and": lambda a, b: a & b, "i32.or": lambda a, b: a | b,
    "i32.xor": lambda a, b: a ^ b, "i32.eq": lambda a, b: int(a == b), "i32.ne": lambda a, b: int(a != b),
    "i32.lt_u": lambda a, b: int(a < b), "i32.gt_u": lambda a, b: int(a > b),
    "i32.le_u": lambda a, b: int(a <= b), "i32.ge_u": lambda a, b: int(a >= b),
}


class WasmError(ValueError):
    pass


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.pos = data, 0

    def byte(self) -> int:
        if self.pos >= len(self.data):
            raise WasmError("모듈이 중간에 끊겼다")
        self.pos += 1
        return self.data[self.pos - 1]

    def u(self) -> int:
        result = shift = 0
        while True:
            b = self.byte()
            result |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                return result
            if shift > 35:
                raise WasmError("LEB128 이 너무 길다")

    def s(self) -> int:
        result = shift = 0
        while True:
            b = self.byte()
            result |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                if b & 0x40:
                    result -= 1 << shift
                return result & MASK
            if shift > 35:
                raise WasmError("LEB128 이 너무 길다")

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise WasmError("모듈이 중간에 끊겼다")
        self.pos += n
        return self.data[self.pos - n:self.pos]

    def name(self) -> str:
        return self.take(self.u()).decode("utf-8")


def _decode(code: bytes) -> list[tuple[str, int]]:
    r, out = _Reader(code), []
    while r.pos < len(code):
        op = r.byte()
        if op in NO_IMM:
            out.append((NO_IMM[op], 0))
        elif op in (0x02, 0x03):
            if r.byte() != 0x40:
                raise WasmError("값을 내는 block/loop 는 견본에서 안 된다")
            out.append(("block" if op == 0x02 else "loop", 0))
        elif op in (0x0C, 0x0D):
            out.append(("br" if op == 0x0C else "br_if", r.u()))
        elif op in (0x20, 0x21, 0x22):
            out.append((("local.get", "local.set", "local.tee")[op - 0x20], r.u()))
        elif op == 0x41:
            out.append(("i32.const", r.s()))
        elif op == 0x2D:
            r.u()
            out.append(("i32.load8_u", r.u()))
        else:
            raise WasmError(f"지원하지 않는 명령 0x{op:02x}")
    return out


def _matching_ends(body: list[tuple[str, int]]) -> dict[int, int]:
    """block/loop 마다 짝이 되는 end 자리를 미리 찾아 둔다."""
    stack, ends = [], {}
    for i, (op, _) in enumerate(body):
        if op in ("block", "loop"):
            stack.append(i)
        elif op == "end" and stack:
            ends[stack.pop()] = i
    if stack:
        raise WasmError("block/loop 의 end 가 모자란다")
    return ends


class Module:
    def __init__(self, data: bytes) -> None:
        r = _Reader(data)
        if r.take(8) != b"\0asm\x01\0\0\0":
            raise WasmError("Wasm 1판 모듈이 아니다")
        types, funcs, codes, self.exports, pages = [], [], [], {}, 0
        while r.pos < len(data):
            sid, size = r.byte(), r.u()
            sec = _Reader(r.take(size))
            if sid == 0:
                continue                                   # 사용자 정의 절(이름 등)은 건너뜀
            if sid == 2:
                raise WasmError("가져오기(import)가 있는 모듈은 거절 — 이 해석기는 밖으로 여는 문이 0개")
            if sid == 1:
                for _ in range(sec.u()):
                    if sec.byte() != 0x60:
                        raise WasmError("함수 형식이 아니다")
                    params = [sec.byte() for _ in range(sec.u())]
                    results = [sec.byte() for _ in range(sec.u())]
                    if any(t != 0x7F for t in params + results) or len(results) > 1:
                        raise WasmError("견본은 i32 만 다룬다")
                    types.append((len(params), len(results)))
            elif sid == 3:
                funcs = [sec.u() for _ in range(sec.u())]
            elif sid == 5:
                if sec.u() != 1:
                    raise WasmError("메모리는 하나만")
                flag = sec.byte()
                pages = sec.u()
                if flag:
                    sec.u()
                if pages > 16:
                    raise WasmError("메모리 16쪽(1MiB) 넘게는 안 받는다")
            elif sid == 7:
                for _ in range(sec.u()):
                    name, kind, index = sec.name(), sec.byte(), sec.u()
                    self.exports[name] = (kind, index)
            elif sid == 10:
                for _ in range(sec.u()):
                    body = _Reader(sec.take(sec.u()))
                    nlocals = 0
                    for _ in range(body.u()):
                        count = body.u()
                        if body.byte() != 0x7F:
                            raise WasmError("견본은 i32 지역 변수만")
                        nlocals += count
                    ops = _decode(body.data[body.pos:])
                    codes.append((nlocals, ops, _matching_ends(ops)))
            else:
                raise WasmError(f"견본이 모르는 절 {sid}")
        if len(funcs) != len(codes):
            raise WasmError("함수 수와 코드 수가 다르다")
        self.funcs = [(types[t], code) for t, code in zip(funcs, codes)]
        self.memory = bytearray(pages * PAGE)

    def call(self, name: str, *args: int, fuel: int = 5_000_000) -> int | None:
        kind, index = self.exports.get(name, (None, None))
        if kind != 0:
            raise WasmError(f"내보낸 함수 {name} 이 없다")
        (nparams, nresults), (nlocals, ops, ends) = self.funcs[index]
        if len(args) != nparams:
            raise WasmError("인자 수가 다르다")
        local = [a & MASK for a in args] + [0] * nlocals
        stack: list[int] = []
        labels: list[tuple[str, int, int, int]] = []     # (종류, 시작, 끝, 스택 높이)
        pc = 0
        while pc < len(ops):
            fuel -= 1
            if fuel < 0:
                raise WasmError("연료 상한 초과(끝나지 않는 고리?)")
            op, imm = ops[pc]
            if op in BINARY:
                b, a = stack.pop(), stack.pop()
                stack.append(BINARY[op](a, b))
            elif op == "i32.const":
                stack.append(imm)
            elif op == "local.get":
                stack.append(local[imm])
            elif op == "local.set":
                local[imm] = stack.pop()
            elif op == "local.tee":
                local[imm] = stack[-1]
            elif op == "i32.eqz":
                stack.append(int(stack.pop() == 0))
            elif op == "drop":
                stack.pop()
            elif op == "i32.load8_u":
                at = stack.pop() + imm
                if at >= len(self.memory):
                    raise WasmError("메모리 밖 읽기")
                stack.append(self.memory[at])
            elif op in ("block", "loop"):
                labels.append((op, pc, ends[pc], len(stack)))
            elif op == "end":
                if labels:
                    labels.pop()
                else:
                    break                                  # 함수 끝
            elif op in ("br", "br_if"):
                if op == "br_if" and stack.pop() == 0:
                    pc += 1
                    continue
                kind_, start, end, height = labels[-1 - imm]
                del stack[height:]
                if kind_ == "loop":
                    del labels[len(labels) - imm:]
                    pc = start + 1
                else:
                    del labels[len(labels) - 1 - imm:]
                    pc = end + 1
                continue
            elif op == "return":
                break
            pc += 1
        return stack[-1] if nresults else None
