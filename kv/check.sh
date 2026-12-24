#!/bin/sh
# Functional checks every implementation must pass: check.sh BASE_URL NATS_URL
set -u; u=$1; n=$2; fail=0; k=check$$; t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
want() { # name expected-status curl-args...
  name=$1; code=$2; shift 2; got=$(curl -s -m 10 -o "$t/out" -w '%{http_code}' "$@")
  [ "$got" = "$code" ] && echo "ok   $name" || { echo "FAIL $name: $got, wanted $code"; fail=1; }
}
same() { cmp -s "$2" "$3" && echo "ok   $1" || { echo "FAIL $1"; fail=1; }; }
printf 'hello nats' > "$t/small"; head -c 300000 /dev/urandom > "$t/big"; : > "$t/empty"
want put 204 -X PUT --data-binary "@$t/small" "$u/$k-greeting"
nats -s "$n" kv get bench "$k-greeting" --raw > "$t/raw"; same 'value is in NATS' "$t/small" "$t/raw"
want get 200 "$u/$k-greeting"; same 'get returns the value' "$t/small" "$t/out"
want 'query is not the key' 200 "$u/$k-greeting?x=1"
nats -s "$n" kv put bench "$k-outside" from-cli > /dev/null; want 'get a value NATS wrote' 200 "$u/$k-outside"
want 'put 300 kB' 204 -X PUT --data-binary "@$t/big" "$u/$k-big"; want 'get 300 kB' 200 "$u/$k-big"; same '300 kB is byte-exact' "$t/big" "$t/out"
want 'put empty' 204 -X PUT --data-binary "@$t/empty" "$u/$k-empty"; want 'get empty' 200 "$u/$k-empty"; same 'empty stays empty' "$t/empty" "$t/out"
want missing 404 "$u/$k-not-there"; want 'no key' 400 "$u/"; want delete 405 -X DELETE "$u/$k-greeting"; want post 405 -X POST -d x "$u/$k-greeting"; want 'made-up method' 405 -X BREW "$u/$k-greeting"
want 'key NATS refuses' 500 "$u/bad%20key"
for x in greeting outside big empty; do nats -s "$n" kv del bench "$k-$x" -f > /dev/null; done
exit $fail
