"""Divisor Sum Sprint: sigma(X) for up to 128 integers below 2^62.

Strategy, tuned for the mix the rules describe (a few hard semiprimes,
many primes, smooth numbers, prime powers and perfect squares):

* strip the factor 2 by trailing zeros, then trial-divide by odd
  primes below 100 (anything harder is cheaper to split with rho
  than to trial-divide further);
* deterministic Miller-Rabin for < 2^64 (the known 7-base set), so
  primes and strong pseudoprimes are decided exactly;
* perfect-square (and cube) extraction before rho, which turns the
  squares test from the slowest case into the fastest;
* a short Fermat probe for products of two close primes;
* Pollard-Brent rho run on several composites at once through their
  product (CRT batching): one sequence modulo n1*n2*n3 projects
  onto the rho sequence of each factor, so a group of three hard
  numbers costs little more than the slowest single one.  A batch
  gcd every 256 steps identifies which component split, with a
  step-by-step backtrack when a whole component divides the batch
  product; a component whose cycle closes without a factor is
  retried alone with a different polynomial constant.
"""

import os
import sys
from math import gcd, isqrt

# Odd primes below 100.
SMALL_PRIMES = (
    3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59,
    61, 67, 71, 73, 79, 83, 89, 97,
)

# Deterministic Miller-Rabin bases for n < 2^64.
MR_BASES = (2, 325, 9375, 28178, 450775, 9780504, 1795265022)


def is_prime(n):
    """Exact primality for n < 2^64; n is odd and free of small factors."""
    d = n - 1
    s = (d & -d).bit_length() - 1
    d >>= s
    for a in MR_BASES:
        a %= n
        if a == 0:
            continue
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def pollard_batch(ns, c=2, seed=2):
    """One proper factor for each n in ns (None where this run failed).

    Runs Brent's rho on the product N of the still-unsplit numbers.
    The sequence modulo N reduces to the rho sequence modulo each
    component, so every component is being factored simultaneously.
    """
    result = {}
    remaining = list(ns)
    modulus = 1
    for n in remaining:
        modulus *= n
    y = seed % modulus
    r = 1
    while remaining:
        if r > 1 << 22:
            break
        x = y
        for _ in range(r):
            y = (y * y + c) % modulus
        k = 0
        while k < r and remaining:
            ys = y
            m = 256 if r - k > 256 else r - k
            q = 1
            for _ in range(m):
                y = (y * y + c) % modulus
                q = q * (x - y) % modulus
            g = gcd(q, modulus)
            if g > 1:
                newly = []
                for n in remaining:
                    gi = gcd(g, n)
                    if 1 < gi < n:
                        result[n] = gi
                        newly.append(n)
                    elif gi == n:
                        # The whole component divides the batch
                        # product: replay the batch for this n alone
                        # to find the step where a factor appeared.
                        xi = x % n
                        yi = ys % n
                        gg = 1
                        for _ in range(m):
                            yi = (yi * yi + c) % n
                            gg = gcd(xi - yi, n)
                            if gg > 1:
                                break
                        if 1 < gg < n:
                            result[n] = gg
                        else:
                            result[n] = None  # cycle closed, retry
                        newly.append(n)
                if newly:
                    done = set(newly)
                    remaining = [n for n in remaining if n not in done]
                    if not remaining:
                        break
                    modulus = 1
                    for n in remaining:
                        modulus *= n
                    x %= modulus
                    y %= modulus
            k += m
        r <<= 1
    for n in remaining:
        result.setdefault(n, None)
    return result


def pollard_one(n):
    """Proper factor of composite n, trying several polynomials."""
    for c in (2, 3, 5, 7, 11, 13, 17, 19):
        d = pollard_batch([n], c=c, seed=2 + c)[n]
        if d is not None:
            return d
    # Practically unreachable; a plain trial division to 10^6 as a
    # last resort keeps the program correct rather than looping.
    p = 101
    while p * p <= n:
        if n % p == 0:
            return p
        p += 2
    return n


def fermat_probe(n, steps=40):
    """Factor of n if it is a product of two close primes, else None."""
    a = isqrt(n)
    if a * a < n:
        a += 1
    for _ in range(steps):
        b2 = a * a - n
        b = isqrt(b2)
        if b * b == b2 and a > b:
            return a - b
        a += 1
    return None


def cube_root_exact(n):
    """r if n == r**3 exactly, else None (float seed, exact check)."""
    r = int(round(n ** (1.0 / 3.0)))
    for cand in (r - 2, r - 1, r, r + 1, r + 2):
        if cand > 1 and cand * cand * cand == n:
            return cand
    return None


def sigma_all(xs):
    """sigma(x) for each x in xs, factoring shared work only once."""
    counts = {x: {} for x in set(xs)}
    # Work items: (owner x, multiplicity, value still to factor).
    pending = [(x, 1, x) for x in counts]
    split_cache = {}

    while pending:
        nxt = []
        hard = []  # items needing rho: (x, mult, n)
        for x, mult, n in pending:
            if n == 1:
                continue
            fac = counts[x]
            # Strip factors of two in one step.
            e = (n & -n).bit_length() - 1
            if e:
                fac[2] = fac.get(2, 0) + e * mult
                n >>= e
                if n == 1:
                    continue
            # Trial division by odd primes below 100.
            for p in SMALL_PRIMES:
                if p * p > n:
                    break
                if n % p == 0:
                    e = 0
                    while n % p == 0:
                        n //= p
                        e += 1
                    fac[p] = fac.get(p, 0) + e * mult
                    if n == 1:
                        break
            if n == 1:
                continue
            if n < 10000 or is_prime(n):
                # Below 100^2 the trial division above was complete.
                fac[n] = fac.get(n, 0) + mult
                continue
            r = isqrt(n)
            if r * r == n:
                nxt.append((x, mult * 2, r))
                continue
            r = cube_root_exact(n)
            if r is not None:
                nxt.append((x, mult * 3, r))
                continue
            if n > 1 << 40:
                d = fermat_probe(n)
                if d is not None and 1 < d < n:
                    nxt.append((x, mult, d))
                    nxt.append((x, mult, n // d))
                    continue
            hard.append((x, mult, n))

        if hard:
            # Batch rho over the distinct hard values, largest first
            # so groups hold numbers of similar difficulty.
            todo = sorted({n for _, _, n in hard
                           if n not in split_cache}, reverse=True)
            for i in range(0, len(todo), 3):
                group = todo[i:i + 3]
                found = pollard_batch(group)
                for n in group:
                    d = found[n]
                    if d is None:
                        d = pollard_one(n)
                    split_cache[n] = d
            for x, mult, n in hard:
                d = split_cache[n]
                nxt.append((x, mult, d))
                nxt.append((x, mult, n // d))
        pending = nxt

    out = {}
    for x, fac in counts.items():
        s = 1
        for p, e in fac.items():
            s *= (pow(p, e + 1) - 1) // (p - 1)
        out[x] = s
    return [out[x] for x in xs]


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR") or "/input"
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    if os.path.isdir(in_dir):
        names = [f for f in os.listdir(in_dir) if f.endswith(".in")]
        names.sort()
        with open(os.path.join(in_dir, names[0]), "rb") as fh:
            data = fh.read()
        stem = names[0][:-3]
    else:
        data = sys.stdin.buffer.read()
        stem = None
    nums = list(map(int, data.split()))
    xs = nums[1:1 + nums[0]] if nums else []
    text = "\n".join(map(str, sigma_all(xs)))
    if text:
        text += "\n"
    if stem is not None and os.path.isdir(out_dir):
        with open(os.path.join(out_dir, stem + ".out"), "w") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
