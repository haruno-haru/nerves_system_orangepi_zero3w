# Crypto Engine known-answer diagnostic

`ce-afalg-kat` uses the standard Linux AF_ALG interface. It binds exactly the
requested algorithm name, checks fixed expected bytes and fails on unavailable
providers, short results, mismatches or deadlines. It does not load drivers or
configure entropy sources, keys, clock rates or algorithm priorities.

Cipher vectors are the four-block examples in
[NIST SP800-38A Appendix F](https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication800-38a.pdf),
sections F.2.1, F.2.5, F.5.1 and F.5.5. Encryption and decryption each compare
against independent expected bytes. SHA256 covers empty input, `abc` and a
4096-byte sequence whose byte at index `i` is `(73*i+19) mod 256`. The latter
digest is independently checked with Python hashlib before device execution.

Build with the existing SDK:

```sh
examples/bringup/native/build-ce-afalg-kat.sh SDK_DIRECTORY NEW_OUTPUT_DIRECTORY
```

The intended hardware providers are `ss-cbc-aes`, `ss-ctr-aes` and `ss-sha256`:

```sh
ce-afalg-kat ss-cbc-aes cbc128
ce-afalg-kat ss-cbc-aes cbc256
ce-afalg-kat ss-ctr-aes ctr128
ce-afalg-kat ss-ctr-aes ctr256
ce-afalg-kat ss-ctr-aes ctr128-contract
ce-afalg-kat ss-ctr-aes ctr256-contract
ce-afalg-kat ss-sha256 sha256-abc
ce-afalg-kat ss-sha256 sha256-blocks
ce-afalg-kat ss-sha256 sha256-empty
```

The CTR contract suites reuse one transform across independent encryption and
decryption requests, exercise lengths 0, 1, 15, 17, 31, 33 and 63, and change the
IV to the next counter value using the remaining NIST reference blocks. A
64-byte operation read as 16 plus 48 bytes checks counter continuation between
AF_ALG reads. Each operation checks output guards as well as expected bytes.
Zero-length operations check the socket contract and do not prove hardware use.

Hardware acceptance additionally requires the expected provider/module records
in `/proc/crypto`, CE interrupt activity for each invocation and healthy device
state afterward. A successful run against generic names such as `cbc(aes)` on
a development host validates the diagnostic, not the board's Crypto Engine.
The Linux host test includes an intentionally corrupted expected answer and
an unavailable provider to check rejection. This is bounded functional testing,
not cryptographic certification or exhaustive algorithm qualification.

Run empty-message hashing last and separately: the vendor driver still submits
hardware work for that edge case. Its task deadline is ten seconds; this tool
allows twelve seconds per socket operation and thirty seconds per process.
