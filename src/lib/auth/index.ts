import { cookies } from 'next/headers';
import { SignJWT, jwtVerify } from 'jose';
import { upsertUser } from '../db/queries';

export interface SessionUser {
  id: string;
  name: string;
  email: string;
  type: 'regular' | 'guest';
  role?: 'user' | 'admin';
}

export interface Session {
  user: SessionUser;
}

function getAuthSecret(): Uint8Array {
  const secret = process.env.AUTH_SECRET;
  if (!secret || secret.length < 32) {
    throw new Error('AUTH_SECRET environment variable must be at least 32 characters');
  }
  return new TextEncoder().encode(secret);
}

export async function signSessionToken(user: SessionUser): Promise<string> {
  return new SignJWT({
    id: user.id,
    name: user.name,
    email: user.email,
    type: user.type,
    role: user.role ?? 'user',
  })
    .setProtectedHeader({ alg: 'HS256' })
    .setIssuedAt()
    .setExpirationTime('7d')
    .sign(getAuthSecret());
}

export async function verifySessionToken(token: string): Promise<SessionUser | null> {
  try {
    const { payload } = await jwtVerify(token, getAuthSecret(), {
      algorithms: ['HS256'],
    });
    if (
      typeof payload.id === 'string' &&
      (payload.type === 'regular' || payload.type === 'guest')
    ) {
      return {
        id: payload.id,
        name: typeof payload.name === 'string' ? payload.name : 'User',
        email: typeof payload.email === 'string' ? payload.email : `${payload.id}@example.com`,
        type: payload.type,
        role: payload.role === 'admin' ? 'admin' : 'user',
      };
    }
    return null;
  } catch {
    return null;
  }
}

export async function getCurrentSession(): Promise<Session | null> {
  const cookieStore = await cookies();
  const sessionCookie = cookieStore.get('agent_session')?.value;

  if (!sessionCookie) {
    return null;
  }

  const user = await verifySessionToken(sessionCookie);
  if (!user) {
    return null;
  }

  // Ensure user exists in database in background (graceful if DB not connected)
  upsertUser({
    id: user.id,
    name: user.name,
    email: user.email,
    type: user.type,
  }).catch(() => {});

  return { user };
}
