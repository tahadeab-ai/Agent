import { NextRequest, NextResponse } from 'next/server';
import crypto from 'crypto';
import { getCurrentSession, signSessionToken, type SessionUser } from '@/lib/auth';

export async function GET() {
  const session = await getCurrentSession();
  if (!session) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }
  return NextResponse.json(session);
}

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const type: 'regular' | 'guest' = body.type === 'guest' ? 'guest' : 'regular';
    const userId = `user_${crypto.randomUUID()}`;
    const user: SessionUser = {
      id: userId,
      name: type === 'guest' ? 'Guest User' : 'User',
      email: `${userId}@example.com`,
      type,
      role: 'user',
    };

    const token = await signSessionToken(user);
    const response = NextResponse.json({ success: true, user });
    response.cookies.set('agent_session', token, {
      httpOnly: true,
      secure: process.env.NODE_ENV === 'production',
      sameSite: 'lax',
      path: '/',
      maxAge: 60 * 60 * 24 * 7, // 7 days
    });

    return response;
  } catch {
    return NextResponse.json({ error: 'Failed to create session' }, { status: 400 });
  }
}
