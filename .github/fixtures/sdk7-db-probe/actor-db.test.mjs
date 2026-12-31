// Test-only fixture: runs exact PR17 overlay functions against a fresh disposable Postgres.
// No application source rewrites, mock DB, external provider, or Telegram call.
import assert from 'node:assert/strict';
import { test, after } from 'node:test';
import { createRequire, registerHooks } from 'node:module';
import { readFileSync, existsSync } from 'node:fs';
import { resolve, join, dirname } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { randomUUID } from 'node:crypto';
import { setTimeout as sleep } from 'node:timers/promises';

const project = resolve(process.env.FIXTURE_PROJECT ?? '');
assert.ok(project.endsWith('/project'));
assert.equal(process.env.POSTGRES_URL, undefined);
for (const key of ['AUTH_SECRET','CRON_SECRET','TELEGRAM_WEBHOOK_SECRET','TELEGRAM_BOT_TOKEN',
  'AI_GATEWAY_API_KEY','OPENAI_API_KEY','ANTHROPIC_API_KEY','COMPOSIO_API_KEY','DATABASE_URL']) {
  assert.equal(process.env[key], undefined, key);
}
const requireFromProject = createRequire(join(project, 'package.json'));
const ts = requireFromProject('typescript');
const postgres = requireFromProject('postgres');
const srcRoot = join(project, 'src') + '/';
registerHooks({
  resolve(specifier, context, nextResolve) {
    const parent = context.parentURL?.startsWith('file:') ? fileURLToPath(context.parentURL) : '';
    let candidate;
    if (parent.startsWith(srcRoot) && specifier.startsWith('@/')) candidate = join(srcRoot, specifier.slice(2));
    else if (parent.startsWith(srcRoot) && specifier.startsWith('.')) candidate = resolve(dirname(parent), specifier);
    if (candidate) {
      assert.ok(candidate.startsWith(srcRoot));
      for (const file of [candidate, candidate + '.ts', join(candidate, 'index.ts')]) {
        if (file.endsWith('.ts') && existsSync(file)) return { url: pathToFileURL(file).href, shortCircuit: true };
      }
    }
    // Synthetic cookie seam only for the exact production auth module. The JWT,
    // live actor lookup and HTTP handler remain real; no Next request context/server.
    if (parent === join(srcRoot, 'lib/auth/index.ts') && specifier === 'next/headers') {
      const source = `export async function cookies() { return { get(name) {
        const value = globalThis[Symbol.for('agent.synthetic-soul-cookie')];
        return name === 'agent_session' && typeof value === 'string' ? {value} : undefined;
      } }; }`;
      return { url: 'data:text/javascript,' + encodeURIComponent(source), shortCircuit: true };
    }
    if (parent.startsWith(srcRoot) && specifier === 'next/server') {
      return nextResolve('next/server.js', context);
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.startsWith('file:')) {
      const path = fileURLToPath(url);
      if (path.startsWith(srcRoot) && path.endsWith('.ts')) {
        const source = ts.transpileModule(readFileSync(path, 'utf8'), {
          compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022,
            isolatedModules: true, verbatimModuleSyntax: false },
          reportDiagnostics: true, fileName: path,
        });
        assert.equal(source.diagnostics?.filter(d => d.category === ts.DiagnosticCategory.Error).length ?? 0, 0);
        return { format: 'module', source: source.outputText, shortCircuit: true };
      }
    }
    return nextLoad(url, context);
  },
});
assert.match(process.env.FIXTURE_DB_PASSWORD ?? '', /^[0-9a-f]{32}$/);
assert.ok(process.env.FIXTURE_PG_SOCKET?.startsWith(process.env.HOME + '/agent-pg-fixture.'));
const APP_URL = 'postgres://fixture_app:' + process.env.FIXTURE_DB_PASSWORD + '@127.0.0.1:55432/agent_fixture';
process.env.POSTGRES_URL = APP_URL;
const queries = await import(pathToFileURL(join(srcRoot, 'lib/db/queries.ts')));
const actorContract = await import(pathToFileURL(join(srcRoot, 'lib/ai/actor-contract.ts')));
const admin = postgres({ host: process.env.FIXTURE_PG_SOCKET, port: 55432, username:'fixture_owner', database:'agent_fixture', max: 4, idle_timeout:1, connect_timeout:3, prepare:false });
delete process.env.FIXTURE_DB_PASSWORD;
const rawApp = postgres(APP_URL, { max: 2, idle_timeout: 1, connect_timeout: 3, prepare: false });
let fetchAttempts = 0;
globalThis.fetch = async () => { fetchAttempts++; throw new Error('External fetch forbidden in fixture'); };
after(async () => {
  assert.equal(fetchAttempts, 0, 'no outbound fetch calls');
  await Promise.all([admin.end({ timeout: 3 }), rawApp.end({ timeout: 3 })]);
});
const usersById = async id => (await admin`select * from users where id=${id}`)[0];
const create = async (id, type = 'regular') => {
  assert.equal(await queries.createSessionActor({ id, type, email: id+'@example.invalid', name: id }), true);
  return { id, type };
};
const issue = async (id, expires = new Date(Date.now()+60000)) => {
  const token = randomUUID();
  assert.equal(await queries.createTelegramLinkToken(id, token, expires), true);
  return token;
};
async function waitForBlocked(operation, deadlineMs = 1000, minimum = 1) {
  const until = Date.now()+deadlineMs;
  while (Date.now()<until) {
    const rows = await admin`select query from pg_stat_activity
      where usename='fixture_app' and datname='agent_fixture' and wait_event_type='Lock'`;
    if (rows.filter(row => operation.test(row.query)).length >= minimum) return;
    await sleep(20);
  }
  assert.fail('Expected app SQL lock waiter not observed');
}

test('fixture app role is not owner, superuser, or schema writer', async () => {
  const [row] = await rawApp`select current_user as who, current_database() as db,
    rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls,
    has_database_privilege(current_user,current_database(),'TEMP') as create_temp,
    has_database_privilege(current_user,current_database(),'CREATE') as create_database_objects,
    has_schema_privilege(current_user,'public','CREATE') as create_schema,
    has_table_privilege(current_user,'users','TRUNCATE') as truncate_users
    from pg_roles where rolname=current_user`;
  assert.deepEqual([row.who,row.db], ['fixture_app','agent_fixture']);
  for (const field of ['rolsuper','rolcreatedb','rolcreaterole','rolreplication','rolbypassrls','create_temp','create_database_objects','create_schema','truncate_users']) assert.equal(row[field],false,field);
  await assert.rejects(rawApp`create table fixture_must_not_create(id int)`, { code: '42501' });
  await assert.rejects(rawApp`create temp table fixture_must_not_create_temp(id int)`, { code: '42501' });
});

test('duplicate session creation never overwrites or promotes; missing actor is not recreated', async () => {
  const created = await Promise.all([
    queries.createSessionActor({ id:'duplicate',type:'guest',email:'guest@example.invalid',name:'guest' }),
    queries.createSessionActor({ id:'duplicate',type:'regular',email:'regular@example.invalid',name:'regular' }),
  ]);
  assert.equal(created.filter(Boolean).length,1);
  const stored = await usersById('duplicate');
  assert.equal(stored.type, created[0] ? 'guest' : 'regular');
  assert.equal(stored.name, created[0] ? 'guest' : 'regular');
  const guest = await create('locked-guest','guest');
  assert.equal(await queries.createSessionActor({ ...guest, type:'regular',name:'promote',email:'changed@example.invalid'}),false);
  assert.equal((await usersById(guest.id)).type,'guest');
  await assert.rejects(queries.requireLiveActor({ ...guest,type:'regular'}));
  await assert.rejects(queries.updateUserSoul({ ...guest,type:'regular'},'bad'));
  assert.equal(await queries.createTelegramLinkToken(guest.id,randomUUID(),new Date(Date.now()+60000)),false);
  assert.equal(await queries.createTelegramLinkToken('missing',randomUUID(),new Date(Date.now()+60000)),false);
  assert.equal(await queries.getUserById('missing'),null);
  await assert.rejects(queries.updateUserSoul({ id:'missing',type:'regular'},'bad'));
  assert.equal(await queries.getUserById('missing'),null);
  const regular=await create('revoked-actor');
  await admin`delete from users where id=${regular.id}`;
  await assert.rejects(queries.requireLiveActor(regular));
  await assert.rejects(queries.updateUserSoul(regular,'bad'));
  assert.equal(await queries.getUserById(regular.id),null);
});

test('live actor type checked again by soul UPDATE after concurrent type change', async () => {
  const actor=await create('soul-race');
  let op;
  await admin.begin(async tx => {
    await tx`select id from users where id=${actor.id} for update`;
    op=queries.updateUserSoul(actor,'must-not-write');
    op.catch(()=>{});
    await waitForBlocked(/update\s+"users"/i);
    await tx`update users set type='guest' where id=${actor.id}`;
  });
  assert.equal(await op,false);
  const row=await usersById(actor.id);
  assert.equal(row.type,'guest');
  assert.equal(row.soul,null);
});

test('one token concurrently presented in two private chats: only one can bind, replay denied', async () => {
  const a=await create('same-token');
  const token=await issue(a.id);
  let calls;
  await admin.begin(async tx=>{
    await tx`lock table users in share row exclusive mode`;
    calls=[queries.consumeTelegramLinkToken(token,'1001'),queries.consumeTelegramLinkToken(token,'1002')];
    calls.forEach(call=>call.catch(()=>{}));
    await waitForBlocked(/lock table "users"/i,1000,2);
  });
  const r=await Promise.all(calls);
  assert.equal(r.filter(Boolean).length,1);
  const row=await usersById(a.id);
  assert.equal(row.telegram_chat_id,r[0]?'1001':'1002');
  assert.equal(row.telegram_link_token,null);
  assert.equal(row.telegram_link_token_expires_at,null);
  assert.equal(await queries.consumeTelegramLinkToken(token,'1001'),null);
  assert.equal(await queries.consumeTelegramLinkToken(token,'1002'),null);
  const newToken=await issue(a.id);
  const otherChat=row.telegram_chat_id==='1001'?'1002':'1001';
  assert.equal(await queries.consumeTelegramLinkToken(newToken,otherChat),null);
  assert.equal((await usersById(a.id)).telegram_chat_id,row.telegram_chat_id);
});

test('two distinct tokens concurrently presented in same private chat: no cross-account overwrite', async () => {
  const a=await create('same-chat-a'), b=await create('same-chat-b');
  const [ta,tb]=await Promise.all([issue(a.id),issue(b.id)]);
  let calls;
  await admin.begin(async tx=>{
    await tx`lock table users in share row exclusive mode`;
    calls=[queries.consumeTelegramLinkToken(ta,'2001'),queries.consumeTelegramLinkToken(tb,'2001')];
    calls.forEach(call=>call.catch(()=>{}));
    await waitForBlocked(/lock table "users"/i,1000,2);
  });
  const r=await Promise.all(calls);
  assert.equal(r.filter(Boolean).length,1);
  const bound=await admin`select id from users where telegram_chat_id='2001'`;
  assert.equal(bound.length,1);
  const winner=r[0]?a:b, loser=r[0]?b:a, winnerToken=r[0]?ta:tb, loserToken=r[0]?tb:ta;
  assert.equal(bound[0].id,winner.id);
  assert.equal((await queries.getUserByTelegramChatId('2001')).id,winner.id);
  assert.equal((await usersById(loser.id)).telegram_link_token,loserToken);
  assert.equal(await queries.consumeTelegramLinkToken(winnerToken,'2001'),null);
  assert.equal(await queries.consumeTelegramLinkToken(loserToken,'2001'),null);
});

test('new token issuance racing consumption cannot replay consumed or superseded token', async () => {
  const a=await create('issue-race');
  const older=await issue(a.id), newer=randomUUID();
  let consume, newerOp;
  await admin.begin(async tx=>{
    await tx`lock table users in share row exclusive mode`;
    consume=queries.consumeTelegramLinkToken(older,'3001');
    newerOp=queries.createTelegramLinkToken(a.id,newer,new Date(Date.now()+60000));
    consume.catch(()=>{}); newerOp.catch(()=>{});
    await waitForBlocked(/lock table "users"|update\s+"users"/i,1000,2);
  });
  const [oldResult,newerResult]=await Promise.all([consume,newerOp]);
  assert.equal(newerResult,true);
  const row=await usersById(a.id);
  assert.equal(row.telegram_link_token,newer);
  assert.equal(row.telegram_chat_id,oldResult?'3001':null);
  assert.equal(await queries.consumeTelegramLinkToken(older,'3001'),null);
  assert.equal((await queries.consumeTelegramLinkToken(newer,'3001')).id,a.id);
  assert.equal(await queries.consumeTelegramLinkToken(newer,'3001'),null);
});

test('concurrent issuance on one actor leaves exactly one current token', async () => {
  const a=await create('double-issue');
  const tokens=[randomUUID(),randomUUID()];
  let calls;
  await admin.begin(async tx=>{
    await tx`lock table users in share row exclusive mode`;
    calls=tokens.map(token=>queries.createTelegramLinkToken(a.id,token,new Date(Date.now()+60000)));
    calls.forEach(call=>call.catch(()=>{}));
    await waitForBlocked(/update\s+"users"/i,1000,2);
  });
  assert.deepEqual(await Promise.all(calls),[true,true]);
  const row=await usersById(a.id);
  assert.ok(tokens.includes(row.telegram_link_token));
  const losing=tokens.find(token=>token!==row.telegram_link_token);
  assert.equal(await queries.consumeTelegramLinkToken(losing,'3101'),null);
  assert.equal((await queries.consumeTelegramLinkToken(row.telegram_link_token,'3101')).id,a.id);
});

test('invalid, expired, duplicate token, ambiguous binding, guest, and noncanonical ID fail closed', async () => {
  const a=await create('invalid-a'), b=await create('invalid-b'), guest=await create('invalid-guest','guest');
  const expired=await issue(a.id,new Date(Date.now()-60000));
  assert.equal(await queries.consumeTelegramLinkToken(expired,'4001'),null);
  const token=await issue(a.id);
  await admin`update users set telegram_link_token=${token},telegram_link_token_expires_at=now()+interval '1 minute' where id=${b.id}`;
  assert.equal(await queries.consumeTelegramLinkToken(token,'4001'),null);
  assert.equal((await usersById(a.id)).telegram_chat_id,null);
  await admin`update users set telegram_chat_id='4002' where id in (${a.id},${b.id})`;
  assert.equal(await queries.getUserByTelegramChatId('4002'),null);
  const guestToken=randomUUID();
  await admin`update users set telegram_link_token=${guestToken},telegram_link_token_expires_at=now()+interval '1 minute',telegram_chat_id='4003' where id=${guest.id}`;
  assert.equal(await queries.consumeTelegramLinkToken(guestToken,'4003'),null);
  assert.equal(await queries.getUserByTelegramChatId('4003'),null);
  assert.equal(await queries.consumeTelegramLinkToken('invalid','4004'),null);
  assert.equal(await queries.consumeTelegramLinkToken(token,'-4004'),null);
  assert.equal(await queries.getUserByTelegramChatId('04003'),null);
});

test('token expires while waiting for table lock; clock_timestamp gate rejects', async () => {
  const a=await create('expiry-race');
  let op;
  await admin.begin(async tx=>{
    await tx`lock table users in share row exclusive mode`;
    const token=randomUUID();
    await tx`update users set telegram_link_token=${token},telegram_link_token_expires_at=clock_timestamp()+interval '1.2 seconds' where id=${a.id}`;
    op=queries.consumeTelegramLinkToken(token,'5001');
    op.catch(()=>{});
    await waitForBlocked(/lock table "users"/i,850);
    const start=Date.now();
    while (Date.now()-start<1600) {
      const [row]=await tx`select telegram_link_token_expires_at<=clock_timestamp() as expired from users where id=${a.id}`;
      if(row.expired) return;
      await sleep(20);
    }
    assert.fail('Server-side expiry never crossed');
  });
  assert.equal(await op,null);
  assert.equal((await usersById(a.id)).telegram_chat_id,null);
});

test('bounded lock timeout returns no success, token remains usable after lock released', async () => {
  const a=await create('lock-timeout');
  const token=await issue(a.id);
  await admin.begin(async tx=>{
    await tx`lock table users in share row exclusive mode`;
    const start=performance.now();
    const op=queries.consumeTelegramLinkToken(token,'6001');
    op.catch(()=>{});
    await waitForBlocked(/lock table "users"/i);
    assert.equal(await op,null);
    const elapsed=performance.now()-start;
    assert.ok(elapsed>=1700&&elapsed<6500,'2s lock timeout expected');
  });
  const row=await usersById(a.id);
  assert.equal(row.telegram_chat_id,null);
  assert.equal(row.telegram_link_token,token);
  assert.equal((await queries.consumeTelegramLinkToken(token,'6001')).id,a.id);
});

test('Telegram turn primary-key admission deduplicates concurrent retries and history is tenant/chat scoped', async () => {
  const a=await create('turn-a'), b=await create('turn-b');
  const msg={userId:a.id,chatId:'7001',role:'user',content:'fixture alpha',messageId:1};
  const results=await Promise.all([queries.saveTelegramTurn(msg),queries.saveTelegramTurn(msg)]);
  assert.equal(results.filter(Boolean).length,1);
  assert.equal((await queries.getTelegramTurns(a.id,'7001')).length,1);
  assert.deepEqual(await queries.getTelegramTurns(a.id,'7002'),[]);
  assert.deepEqual(await queries.getTelegramTurns(b.id,'7001'),[]);
  assert.equal(actorContract.privateTelegramMessage({message:{chat:{id:7001,type:'group'},from:{id:7001,is_bot:false},text:'fixture',message_id:2}}),null);
});

test('genuine empty vs absent actor vs DB failure; affected-row and ownership semantics', async () => {
  const a=await create('jobs-a'), b=await create('jobs-b');
  assert.deepEqual(await queries.getCronJobs(a),[]);
  await assert.rejects(queries.getCronJobs({ id:'absent',type:'regular'}));
  await assert.rejects(queries.getCronJobs({ ...a,type:'guest'}));
  assert.equal(await queries.updateUserSoul(a,'fixture-soul'),true);
  assert.equal(await queries.getUserSoul(a),'fixture-soul');
  await admin`insert into cron_jobs(id,user_id,cron_expression,prompt,next_run_at)
    values ('job-a',${a.id},'0 12 * * *','fixture',now())`;
  assert.equal((await queries.getCronJobs(a)).length,1);
  assert.deepEqual(await queries.getCronJobs(b),[]);
  assert.equal(await queries.deleteCronJob('job-a',b),false);
  await assert.rejects(queries.deleteCronJob('job-a',{...a,type:'guest'}));
  assert.equal(await queries.deleteCronJob('absent',a),false);
  assert.equal(await queries.deleteCronJob('job-a',a),true);
  assert.equal(await queries.deleteCronJob('job-a',a),false);
  await admin`revoke select on users,cron_jobs from fixture_app`;
  try {
    await assert.rejects(queries.getUserById(a.id),/unavailable/i);
    await assert.rejects(queries.getUserById('absent'),/unavailable/i);
    await assert.rejects(queries.getCronJobs(a),/unavailable/i);
  } finally {
    await admin`grant select on users,cron_jobs to fixture_app`;
  }
  delete process.env.POSTGRES_URL;
  try {
    await assert.rejects(queries.getUserById(a.id),/unavailable/i);
    await assert.rejects(queries.getCronJobs(a),/unavailable/i);
  } finally { process.env.POSTGRES_URL=APP_URL; }
  assert.deepEqual(await queries.getCronJobs(a),[]);
});

test('authorized synthetic cron tick stays paused and changes no job rows, no outbound fetch', async () => {
  const a=await create('paused-actor');
  await admin`insert into cron_jobs(id,user_id,cron_expression,prompt,next_run_at)
    values ('paused-job',${a.id},'0 12 * * *','fixture',now()-interval '1 hour')`;
  const before=await admin`select * from cron_jobs order by id`;
  const { GET }=await import(pathToFileURL(join(srcRoot,'app/api/cron/tick/route.ts')));
  let res=await GET(new Request('http://127.0.0.1/cron/tick'));
  assert.equal(res.status,503);
  const synthetic=randomUUID(); process.env.CRON_SECRET=synthetic;
  try {
    res=await GET(new Request('http://127.0.0.1/cron/tick',{headers:{authorization:'Bearer wrong'}}));
    assert.equal(res.status,401);
    res=await GET(new Request('http://127.0.0.1/cron/tick',{headers:{authorization:'Bearer '+synthetic}}));
    assert.equal(res.status,503);
    const body=await res.json();
    assert.deepEqual([body.success,body.status,body.processed,body.completionVerified],[false,'paused',0,false]);
  } finally { delete process.env.CRON_SECRET; }
  assert.deepEqual([...(await admin`select * from cron_jobs order by id`)], [...before]);
  assert.equal(fetchAttempts,0);
});

test('Soul write boundary is shared by actual HTTP, SDK tool and database; legacy data and actor checks remain', async () => {
  const { MAX_SOUL_UTF16_UNITS, isWritableSoulText } =
    await import(pathToFileURL(join(srcRoot,'lib/ai/prompts.ts')));
  const { signSessionToken } = await import(pathToFileURL(join(srcRoot,'lib/auth/index.ts')));
  const { getLocalTools } = await import(pathToFileURL(join(srcRoot,'lib/ai/local-tools.ts')));
  const soulRoute = await import(pathToFileURL(join(srcRoot,'app/api/agent/soul/route.ts')));
  const actor = await create('soul-new-write-boundary');
  const exactBmp = 'أ'.repeat(4000);
  const exactEmoji = '😀'.repeat(2000);
  const oversized = exactEmoji + 'a';
  const cookieKey = Symbol.for('agent.synthetic-soul-cookie');
  assert.equal(MAX_SOUL_UTF16_UNITS,4000);
  assert.equal(exactBmp.length,4000);
  assert.equal(exactEmoji.length,4000);
  assert.equal(oversized.length,4001);
  assert.equal(isWritableSoulText(exactBmp),true);
  assert.equal(isWritableSoulText(exactEmoji),true);
  assert.equal(isWritableSoulText(oversized),false);
  assert.equal(isWritableSoulText('a'.repeat(4001)),false);
  assert.equal(isWritableSoulText(null),false);

  const tool = getLocalTools(actor).setSoul;
  assert.equal(tool.inputSchema.safeParse({soul:exactBmp}).success,true);
  assert.equal(tool.inputSchema.safeParse({soul:exactEmoji}).success,true);
  assert.equal(tool.inputSchema.safeParse({soul:oversized}).success,false);
  assert.equal(tool.inputSchema.safeParse({soul:null}).success,false);

  const post = soul => soulRoute.POST(new Request('http://127.0.0.1/api/agent/soul',{
    method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({soul}),
  }));
  assert.equal(process.env.AUTH_SECRET,undefined);
  assert.equal(globalThis[cookieKey],undefined);
  try {
    process.env.AUTH_SECRET = randomUUID()+randomUUID();
    globalThis[cookieKey] = await signSessionToken({
      ...actor,name:'Synthetic actor',email:'soul@example.invalid',role:'user',
    });
    // Existing oversized values are returned byte-for-byte and not silently truncated.
    await admin`update users set soul=${oversized} where id=${actor.id}`;
    assert.equal(await queries.getUserSoul(actor),oversized);
    let response = await soulRoute.GET();
    assert.equal(response.status,200);
    assert.equal((await response.json()).soul,oversized);

    assert.equal((await post('a'.repeat(4001))).status,400);
    assert.equal((await post(oversized)).status,400);
    assert.equal((await post(null)).status,400);
    assert.equal((await soulRoute.POST(new Request('http://127.0.0.1/api/agent/soul',{
      method:'POST',body:'{',
    }))).status,400);
    assert.equal(await queries.updateUserSoul(actor,oversized),false);
    // Deliberately bypass the SDK input schema with a direct execute call.
    assert.equal((await tool.execute({soul:oversized},{})).success,false);
    assert.equal((await usersById(actor.id)).soul,oversized);

    response = await post(exactBmp);
    assert.equal(response.status,200);
    assert.equal((await response.json()).success,true);
    assert.equal((await usersById(actor.id)).soul,exactBmp);
    assert.equal((await tool.execute({soul:exactEmoji},{})).success,true);
    assert.equal((await usersById(actor.id)).soul,exactEmoji);
    assert.equal((await post(oversized)).status,400);
    assert.equal((await usersById(actor.id)).soul,exactEmoji);

    response = await soulRoute.DELETE();
    assert.equal(response.status,200);
    assert.equal((await response.json()).success,true);
    assert.equal((await usersById(actor.id)).soul,null);

    assert.equal(await queries.updateUserSoul(actor,'preserve'),true);
    await assert.rejects(queries.updateUserSoul({...actor,type:'guest'},exactBmp));
    await assert.rejects(queries.updateUserSoul({...actor,type:'guest'},oversized));
    await assert.rejects(queries.updateUserSoul({id:'missing-soul-actor',type:'regular'},exactBmp));
    assert.equal(await queries.getUserById('missing-soul-actor'),null);
    await admin`update users set type='guest' where id=${actor.id}`;
    assert.equal((await post(exactBmp)).status,401);
    assert.equal((await post(oversized)).status,401);
    await assert.rejects(queries.updateUserSoul(actor,exactBmp));
    await assert.rejects(queries.updateUserSoul(actor,oversized));
    assert.equal((await tool.execute({soul:exactBmp},{})).success,false);
    assert.equal((await usersById(actor.id)).soul,'preserve');
  } finally {
    delete globalThis[cookieKey];
    delete process.env.AUTH_SECRET;
  }
  assert.equal(fetchAttempts,0);
});
