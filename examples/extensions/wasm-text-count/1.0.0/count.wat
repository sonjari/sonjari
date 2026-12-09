;; count.wasm 의 사람이 읽는 원본. count.wasm 은 이 글을 그대로 바이트로 옮긴 것이다(가져오기 0개).
;; UTF-8 바이트 중 이어지는 바이트(10xxxxxx)가 아닌 것 = 코드 포인트 수.
(module
  (memory (export "memory") 1)
  (func (export "count") (param $p i32) (param $len i32) (result i32)
    (local $end i32) (local $n i32)
    local.get $p
    local.get $len
    i32.add
    local.set $end
    block
      loop
        local.get $p
        local.get $end
        i32.ge_u
        br_if 1
        local.get $p
        i32.load8_u
        i32.const 0xC0
        i32.and
        i32.const 0x80
        i32.ne
        local.get $n
        i32.add
        local.set $n
        local.get $p
        i32.const 1
        i32.add
        local.set $p
        br 0
      end
    end
    local.get $n))
