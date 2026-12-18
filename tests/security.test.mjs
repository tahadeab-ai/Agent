import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { SignJWT, jwtVerify } from 'jose';

test('C3: forged or unsigned session cookie is rejected by HS256 verification', async () => {
  const secret = new TextEncoder().encode('test-auth-secret-at-least-32-chars-long');
  const forgedCookie = JSON.stringify({ id: 'user_regular_default', type: 'regular', role: 'admin' });

  let verified = null;
  try {
    const { payload } = await jwtVerify(forgedCookie, secret, { algorithms: ['HS256'] });
    verified = payload;
  } catch {
    verified = null;
  }
  assert.equal(verified, null);

  const validToken = await new SignJWT({ id: 'user-1', type: 'regular', role: 'user' })
    .setProtectedHeader({ alg: 'HS256' })
    .setIssuedAt()
    .setExpirationTime('1h')
    .sign(secret);

  const { payload: validPayload } = await jwtVerify(validToken, secret, { algorithms: ['HS256'] });
  assert.equal(validPayload.id, 'user-1');
  assert.equal(validPayload.role, 'user');
});

test('C4: timingSafeEqual rejects mismatched lengths and invalid secrets', () => {
  const expected = 'super-secret-cron-token';
  const valid = 'super-secret-cron-token';
  const invalid = 'wrong-secret';

  const compare = (aStr, bStr) => {
    const a = Buffer.from(aStr);
    const b = Buffer.from(bStr);
    return a.length === b.length && crypto.timingSafeEqual(a, b);
  };

  assert.equal(compare(valid, expected), true);
  assert.equal(compare(invalid, expected), false);
});
