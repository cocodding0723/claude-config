// lrm-board mod 의 순수 함수 시험. node 내장 러너·타입 제거만 사용(의존성 없음): node --test tests/panel/board.test.mjs
// BOARD_TS=<경로> 로 변형 사본을 시험할 수 있음
import { test } from 'node:test'
import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const target = process.env.BOARD_TS ?? path.join(here, '../../hubs/mods/lrm-board/hooks/board.ts')
const b = await import(pathToFileURL(target).href)

const NOW = Date.UTC(2026, 10, 10, 12, 0, 0)
const sec = ms => Math.floor(ms / 1000)
const auto = (ageMinutes, extra = {}) => ({ version: 1, updatedAt: sec(NOW - ageMinutes * 60000), sources: {}, ...extra })

test('parseAuto: 형식 확인, 깨진 JSON·모양 다름은 예외', () => {
  assert.equal(b.parseAuto(JSON.stringify(auto(1))).version, 1)
  assert.throws(() => b.parseAuto('{"version": 1, "sour'))
  assert.throws(() => b.parseAuto('{"version": 1}'))
  assert.throws(() => b.parseAuto('null'))
})

test('autoBanner: 파일 없음·깨짐·3분 초과는 경고, 3분 이하는 정상', () => {
  assert.equal(b.autoBanner(undefined, 0, undefined, NOW).level, 'missing')
  assert.equal(b.autoBanner(undefined, NOW, 'SyntaxError', NOW).level, 'broken')
  assert.equal(b.autoBanner(auto(3), NOW, undefined, NOW).level, 'ok')
  const stale = b.autoBanner(auto(4), NOW, undefined, NOW)
  assert.equal(stale.level, 'stale')
  assert.match(stale.text, /⚠️ 데이터 4분 0초 전/)
})

test('autoStamp: 파일 안 epoch 우선(수정 시각이 최근이어도 epoch 가 오래되면 멈춤)', () => {
  // 복사·백업 복원으로 수정 시각만 새로워진 경우: 데이터 자체는 30분 전 수집
  assert.equal(b.autoBanner(auto(30), NOW, undefined, NOW).level, 'stale')
  assert.equal(b.autoStamp(auto(30), NOW, NOW), NOW - 30 * 60000)
})

test('autoStamp: epoch 가 없거나 미래(시계 이상)면 수정 시각', () => {
  const mtime = NOW - 3 * 60000
  assert.equal(b.autoStamp({ version: 1, updatedAt: Number.NaN, sources: {} }, mtime, NOW), mtime)
  assert.equal(b.autoStamp(auto(-60), mtime, NOW), mtime)
  assert.equal(b.autoStamp(auto(-1), mtime, NOW), NOW + 60000)
  assert.equal(b.autoStamp(undefined, 0, NOW), undefined)
})

test('fmtAge: 방금·분·시간·일', () => {
  assert.equal(b.fmtAge(0), '방금')
  assert.equal(b.fmtAge(5), '5분 전')
  assert.equal(b.fmtAge(125), '2시간 5분 전')
  assert.equal(b.fmtAge(60 * 72), '3일 전')
  assert.equal(b.fmtAge(undefined), '알 수 없음')
})

test('sourceNote: 실패 원료는 오류 종류와 남은 값의 나이', () => {
  assert.equal(b.sourceNote({ ok: true, err: null, at: sec(NOW), stale: false, value: {} }, NOW), '자동')
  assert.equal(b.sourceNote({ ok: true, err: null, at: sec(NOW), stale: false, value: null, off: true }, NOW), '자동 · 설정 없음')
  assert.equal(b.sourceNote({ ok: false, err: 'timeout', at: sec(NOW - 7 * 60000), stale: true, value: {} }, NOW), '자동 · ⚠ 수집 실패(timeout) · 7분 전 값')
  assert.equal(b.sourceNote({ ok: false, err: 'exit', at: null, stale: true, value: null }, NOW), '자동 · ⚠ 수집 실패(exit) · 값 없음')
})

test('hubLine: 상태·출력 없음·중복·끊김', () => {
  assert.equal(b.hubLine({ hub: 'coord-a-hub', name: 'a', agent: 'claude', state: 'busy', quietMin: 0, connected: true, dup: false }), '작업 중')
  assert.equal(b.hubLine({ hub: 'coord-a-hub', name: 'a', agent: 'claude', state: 'approval', quietMin: 12, connected: false, dup: true }), '승인창 · 12분 출력 없음 · 👥중복 · 🔌끊김')
})

test('pendingLine 없음: Slack 칸은 패널에서 뺐음(결정 대기 한 칸)', () => {
  assert.equal(b.pendingLine, undefined)
})

test('ghLine: --limit 만큼 꽉 차면 숫자 뒤에 +', () => {
  assert.equal(b.ghLine({ repos: [], open: 8, ciFail: 4 }), '열린 PR 8 · CI 실패 4')
  assert.equal(b.ghLine({ repos: [], open: 100, ciFail: 0, capped: true }), '열린 PR 100+ · CI 실패 0')
})

test('headCounts: 자동 허브 값, 없으면 undefined', () => {
  const a = auto(1, { sources: { hubs: { ok: true, err: null, at: 1, stale: false, value: { rows: [], counts: { busy: 2, approval: 1, idle: 3, unknown: 0 } } } } })
  assert.deepEqual(b.headCounts(a), { busy: 2, blocked: 1 })
  assert.equal(b.headCounts(undefined), undefined)
})

test('idleLines: 값 없음·부분 null 이어도 깨지지 않음, 디스크 경고 표시', () => {
  assert.deepEqual(b.idleLines(undefined), [])
  assert.deepEqual(b.idleLines(null), [])
  assert.deepEqual(b.idleLines({ terminals: null, workers: null, workspaces: null, disk: null, wsSize: null }), [])
  const v = {
    terminals: { total: 36, agents: 18 },
    workers: { live: 7, succeeded: 86, failed: 2, stopped: 5, leftover: 1, more: 0, items: [] },
    workspaces: {
      total: 217, noTerminal: 197, more: 177, truncated: false,
      items: [
        { name: 'ws-a', path: '~/a', branch: 'feat/a', ageDays: 49, merged: true },
        { name: 'ws-b', path: '~/b', branch: 'feat/b', ageDays: null, merged: null },
        { name: 'ws-c', path: '~/c', branch: 'feat/c', ageDays: 3, merged: false },
        { name: 'ws-d', path: '~/d', branch: 'feat/d', ageDays: 1, merged: false },
      ],
    },
    disk: { freeGB: 27.2, usedPct: 97, minGB: 50, warn: true },
    wsSize: { gb: null, at: null, dir: '~/orca/workspaces' },
  }
  const lines = b.idleLines(v)
  assert.deepEqual(lines.map(l => l.text), [
    '터미널 없는 워크스페이스 197/217',
    '오래 쉰 것: ws-a 49일 병합됨, ws-b, ws-c 3일 외 194개',
    '종료 뒤 남은 터미널 1 · 살아 있는 워커 7',
    '디스크 여유 27.2GB (97% 사용) ⚠ 50GB 미만',
    '터미널 36개 (에이전트 18)',
  ])
  assert.deepEqual(lines.map(l => l.warn), [false, false, false, true, false])
  const ok = b.idleLines({ ...v, disk: { ...v.disk, freeGB: 80, warn: false }, wsSize: { gb: 12.5, at: 1, dir: '~/orca/workspaces' } })
  assert.equal(ok.some(l => l.warn), false)
  assert.equal(ok.at(-1).text, '~/orca/workspaces 12.5GB')
})

test('idleLines: 워커를 끝까지 못 셌으면 하한 표시, 목록 잘림, du 시간 초과는 이전 값과 함께 표시', () => {
  const base = { terminals: null, disk: null, wsSize: null, workspaces: null }
  const w = { live: 7, succeeded: 1, failed: 0, stopped: 0, leftover: 256, more: 236, items: [] }
  assert.equal(b.idleLines({ ...base, workers: { ...w, seen: 6000, total: 7000, complete: false } })[0].text, '종료 뒤 남은 터미널 256 · 살아 있는 워커 7 (7000건 중 6000건만 셈)')
  assert.equal(b.idleLines({ ...base, workers: { ...w, seen: 2034, total: 2034, complete: true } })[0].text, '종료 뒤 남은 터미널 256 · 살아 있는 워커 7')
  const ws = { total: 9, noTerminal: 1, more: 0, truncated: true, items: [] }
  assert.equal(b.idleLines({ ...base, workers: null, workspaces: ws })[0].text, '터미널 없는 워크스페이스 1/9 · 목록 잘림')
  const dir = '~/orca/workspaces'
  assert.equal(b.idleLines({ ...base, workers: null, wsSize: { gb: 12.5, at: 1, dir, err: 'timeout' } })[0].text, '~/orca/workspaces 12.5GB · ⚠ 측정 시간 초과, 이전 값')
  assert.equal(b.idleLines({ ...base, workers: null, wsSize: { gb: null, at: null, dir, err: 'timeout' } })[0].text, '~/orca/workspaces 크기 ⚠ 측정 시간 초과')
  assert.deepEqual(b.idleLines({ ...base, workers: null, wsSize: { gb: null, at: null, dir, err: null } }), [])
})

test('progressBar: 퍼센트·막대·상태 꼬리, 깨진 값은 0~100% 로 자름', () => {
  assert.equal(b.progressBar({ done: 5, total: 9, eta: '내일 15:00', state: 'on' }, 10).text, '██████░░░░ 56% 5/9  내일 15:00')
  assert.equal(b.progressBar({ done: 1, total: 5, eta: '오늘 밤', state: 'blocked' }, 10).text, '██░░░░░░░░ 20% 1/5  막힘 · 오늘 밤')
  assert.equal(b.progressBar({ done: 1, total: 1, state: 'done' }, 4).text, '████ 100% 1/1  완료')
  assert.equal(b.progressBar({ done: 3, total: 0 }, 4).pct, 0)
  assert.equal(b.progressBar({ done: 9, total: 3 }, 4).pct, 100)
  assert.equal(b.progressBar({ done: NaN, total: 3 }, 4).bar, '░░░░')
})

test('progressGroups: 허브별로 묶고 묶음 표시, 값이 없으면 undefined(옛 작업판 카드으로 복귀)', () => {
  assert.equal(b.progressGroups(undefined), undefined)
  assert.equal(b.progressGroups(null), undefined)
  const g = b.progressGroups({
    counts: { doing: 2, wait: 1, block: 0 },
    notes: [],
    items: [
      { key: 'a', bucket: 'wait', title: 'ui: 병합 대기', group: 'ui', link: '' },
      { key: 'b', bucket: 'doing', title: 'ui: 버튼', group: 'ui', link: '' },
      { key: 'c', bucket: 'doing', title: 'F1 로그인', group: '장부', link: '' },
    ],
  })
  assert.deepEqual(g.map(x => x.group), ['ui', '장부'])
  assert.deepEqual(g[0].lines, ['🔄 ui: 버튼', '⏳ ui: 병합 대기'])
})

test('hubLine: 하위 작업 공간 수, 10개 넘으면 경고', () => {
  const h = { hub: 'coord-a-hub', name: 'a', agent: 'claude', state: 'busy', quietMin: 0, connected: true, dup: false }
  assert.equal(b.hubLine(h, { children: 3, active: 1, warn: false }), '작업 중 · 하위 3개(활동 1)')
  assert.equal(b.hubLine(h, { children: 12, active: 2, warn: true }), '작업 중 · 하위 12개(활동 2) ⚠️')
  assert.equal(b.hubLine(h, { children: 0, active: 0, warn: false }), '작업 중')
  assert.equal(b.hubLine(h), '작업 중')
})

test('confirmApprovals: 확인 목록 항목을 결정 대기 칸 항목(승인 배지)으로, 원료가 없으면 undefined(작업판 카드로 복귀)', () => {
  assert.equal(b.confirmApprovals(undefined), undefined)
  assert.equal(b.confirmApprovals(null), undefined)
  const v = b.confirmApprovals({ todo: 2, done: 0, items: [
    { key: 'a', kind: 'decision', kind_label: '🙋 결정 카드', title: 'D-1 결정', hub: 'alpha', urgency: 3, how: '카드에 답' },
    { key: 'b', kind: 'merge', kind_label: '🔀 PR 병합', title: '#7 머지', hub: '미상', urgency: 1, how: '머지 버튼' },
  ] })
  assert.deepEqual(v, [
    { key: 'a', p: 1, title: '✋ 승인 D-1 결정 (alpha)', why: '🙋 결정 카드', how: '카드에 답' },
    { key: 'b', p: 3, title: '✋ 승인 #7 머지', why: '🔀 PR 병합', how: '머지 버튼' },
  ])
  assert.deepEqual(b.confirmApprovals({ todo: 0, done: 0, items: [] }), [])
})

const conf = (items, at = NOW / 1000 - 60) => ({ ok: true, err: null, at, stale: false, value: { todo: items.length, done: 0, items } })
const ci = (key, title, hub = '미상') => ({ key, kind: 'window', kind_label: '🪟 창 승인', title, hub, urgency: 2, how: '창에서 승인' })

test('mergeApprovals: 원료가 없거나 빈 배열이면 작업판 카드만', () => {
  const hand = [{ p: 2, title: '손 항목' }]
  assert.deepEqual(b.mergeApprovals(undefined, hand, NOW), { items: hand, stale: false })
  assert.deepEqual(b.mergeApprovals(conf([]), hand, NOW), { items: hand, stale: false })
  assert.deepEqual(b.mergeApprovals(undefined, undefined, NOW), { items: [], stale: false })
})

test('mergeApprovals: 원료 항목 + 겹치지 않는 작업판 카드 항목', () => {
  const hand = [{ p: 1, title: '손으로 적은 승인', why: '메인 메모' }]
  const r = b.mergeApprovals(conf([ci('k1', '창 승인 대기', 'alpha')]), hand, NOW)
  assert.equal(r.stale, false)
  assert.deepEqual(r.items.map(i => i.title), ['✋ 승인 창 승인 대기 (alpha)', '손으로 적은 승인'])
})

test('mergeApprovals: 제목이 겹치면 원료 항목에 작업판 카드 why·detail 을 붙이고 중복은 하나', () => {
  const hand = [{ p: 1, title: '창 승인 대기', why: '배포 막힘', detail: ['3번째 요청'] }]
  const r = b.mergeApprovals(conf([ci('k1', '창 승인 대기', 'alpha')]), hand, NOW)
  assert.equal(r.items.length, 1)
  assert.deepEqual(r.items[0], { key: 'k1', p: 2, title: '✋ 승인 창 승인 대기 (alpha)', why: '🪟 창 승인 · 배포 막힘', how: '창에서 승인', detail: ['3번째 요청'] })
})

test('mergeApprovals: 키가 같으면 제목이 달라도 겹침', () => {
  const hand = [{ key: 'k1', p: 1, title: '다른 표현', why: '메모' }]
  assert.equal(b.mergeApprovals(conf([ci('k1', '창 승인 대기')]), hand, NOW).items.length, 1)
})

test('mergeApprovals: 원료가 낡으면 작업판 카드 우선·낡음 표시, 겹치는 건 작업판 카드 것', () => {
  const hand = [{ p: 1, title: '창 승인 대기', why: '손 메모' }, { p: 3, title: '손 전용' }]
  const old = conf([ci('k1', '창 승인 대기'), ci('k2', '원료 전용')], NOW / 1000 - (b.CONFIRM_STALE_MIN + 5) * 60)
  const r = b.mergeApprovals(old, hand, NOW)
  assert.equal(r.stale, true)
  assert.deepEqual(r.items.map(i => i.title), ['창 승인 대기', '손 전용', '✋ 승인 원료 전용'])
  assert.match(r.items[2].why, /⚠ 낡음/)
  assert.equal(b.mergeApprovals(conf([ci('k2', 'x')], null), hand, NOW).stale, true)  // 시각 모르면 낡음
})

test('autoStamp: writtenAt 이 있으면 updatedAt 보다 우선', () => {
  assert.equal(b.autoStamp({ ...auto(5), writtenAt: sec(NOW - 60000) }, 0, NOW), NOW - 60000)
})

const card = (o = {}) => ({ id: 'a-1', title: 'T', p: 1, who: 'u', createdAt: sec(NOW - 5 * 60000), beatAt: sec(NOW - 2 * 60000), startedAt: sec(NOW - 90 * 60000), comments: 0, ...o })
const wb = (o = {}) => ({ counts: { in_progress: 1, open: 0, blocked: 0 }, doing: [], more: 0, ...o })

test('boardLines: 담당·경과·마지막 신호, 넘친 수, 옛 모양도 읽음', () => {
  assert.equal(b.boardLines(undefined), undefined)
  assert.deepEqual(b.boardLines(wb({ doing: [card()], more: 1 }), NOW), [
    { text: 'a-1 T · u · 경과 1시간 30분 · 신호 2분 전', warn: false },
    { text: '외 1개', warn: false },
  ])
  assert.deepEqual(b.boardLines(wb({ doing: [{ id: 'a-1', title: 'T', who: null }] }), NOW), [{ text: 'a-1 T', warn: false }])
})

test('boardLines: 신호가 30분 넘으면 ⚠', () => {
  const r = b.boardLines(wb({ doing: [card({ beatAt: sec(NOW - 31 * 60000) })] }), NOW)
  assert.equal(r[0].warn, true)
  assert.match(r[0].text, /⚠$/)
})

test('cardItems: 결정 카드 → 항목(우선순위+1·설명 줄·답법)', () => {
  const [it] = b.cardItems([card({ p: 0, desc: 'A: 이렇게\nB: 저렇게\n\n추천: A', comments: 2 })], 'decision', NOW)
  assert.equal(it.p, 1)
  assert.equal(it.key, 'board:a-1')
  assert.deepEqual(it.detail, ['A: 이렇게', 'B: 저렇게', '추천: A'])
  assert.equal(it.how, 'Orca 항목에서 답 → bd close a-1')
  assert.equal(it.why, 'a-1 · u · 5분 전 · 코멘트 2')
  assert.deepEqual(b.cardItems(undefined, 'todo', NOW), [])
})

test('cardItems: gate:approval 결정은 승인 배지·승인 답법, ANSWER_HOW 에 승인 종류 없음', () => {
  const [it] = b.cardItems([card({ gate: 'approval', desc: '선택지:\n- 승인\n- 보류' })], 'decision', NOW)
  assert.equal(it.title, `${b.APPROVAL_BADGE} T`)
  assert.equal(it.how, 'Orca 항목에서 승인·보류 → bd close a-1')
  assert.equal(b.ANSWER_HOW.approval, undefined)
  const [plain] = b.cardItems([card({ gate: null })], 'decision', NOW)
  assert.equal(plain.title, 'T')
})

test('mergeApprovals: 배지 붙은 작업판 카드와 확인 목록 항목은 제목으로 겹침 판정', () => {
  const hand = b.cardItems([card({ title: '창 승인 대기', gate: 'approval' })], 'decision', NOW)
  assert.equal(b.mergeApprovals(conf([ci('k1', '창 승인 대기', 'alpha')]), hand, NOW).items.length, 1)
})

test('headlineText·recentLines·blockedLines', () => {
  assert.equal(b.headlineText(wb({ headline: { id: 'e', title: '에픽', done: 2, total: 5, epics: 1 } })), '🎯 에픽 (2/5)')
  assert.equal(b.headlineText(wb({ headline: { id: 'e', title: '에픽', done: 0, total: 0, epics: 3 } })), '🎯 에픽 (0/0) · 열린 epic 3')
  assert.equal(b.headlineText(wb({ headline: null })), undefined)
  assert.deepEqual(b.recentLines(wb({ recent: [{ id: 'x', title: '끝', at: sec(NOW - 120000), reason: null }] }), NOW), ['✅ 끝  · 2분 전'])
  assert.deepEqual(b.blockedLines(wb({ blocked: [card()] })), ['a-1 T · u'])
  assert.deepEqual(b.blockedLines(undefined), [])
})

// ---- 11-17 4칸 패널 ----
const feat = (o = {}) => ({ id: 'e-1', title: '메일함', slug: 'mail', done: 1, total: 3, doing: [{ title: '목록 화면', who: 'w1', beatAt: sec(NOW - 60000) }],
  doingCount: 1, blocked: 0, asks: 0, lastAt: sec(NOW - 60000), closedAt: null, p: 2, ...o })
const okBanner = { level: 'ok', text: '데이터 1초 전' }

test('PANEL_CONFIG: 칸 순서 문제→답할 것→할 일→AI, 임계값 한 곳', () => {
  assert.deepEqual([...b.PANEL_CONFIG.order], ['problem', 'ask', 'todo', 'ai'])
  assert.equal(b.AUTO_STALE_MIN, b.PANEL_CONFIG.staleMin)
  assert.equal(b.PANEL_CONFIG.stuckMin, 15)
})

test('askLines: 막는 AI 수 많은 순 → 오래된 순, 대기 분·답법 한 줄, 승인 배지', () => {
  const cs = [
    { ...card({ id: 'a', title: 'A', createdAt: sec(NOW - 5 * 60000) }), waiting: 0 },
    { ...card({ id: 'b', title: 'B', createdAt: sec(NOW - 2 * 60000) }), waiting: 2 },
    { ...card({ id: 'c', title: 'C', createdAt: sec(NOW - 9 * 60000), gate: 'approval' }), waiting: 0 },
  ]
  const ls = b.askLines(cs, NOW)
  assert.deepEqual(ls.map(l => l.key), ['ask:b', 'ask:c', 'ask:a'])
  assert.equal(ls[0].sub, 'AI 2곳 대기 2분 · 답: Orca 항목에서 답 → bd close b')
  assert.equal(ls[1].text, `${b.APPROVAL_BADGE} C`)
  assert.match(ls[1].sub, /승인·보류/)
})

test('featureState: 답 대기 > 멈춤 의심(15분) > 막힘 > 작업 중 > 쉼, 끝남은 안 봄', () => {
  assert.equal(b.featureState(feat({ asks: 1 }), null, NOW).mark, '?')
  assert.equal(b.featureState(feat({ lastAt: sec(NOW - 20 * 60000) }), null, NOW).mark, '!')
  assert.equal(b.featureState(feat({ lastAt: sec(NOW - 14 * 60000) }), null, NOW).mark, '✻')
  assert.equal(b.featureState(feat({ doing: [], doingCount: 0, blocked: 1 }), null, NOW).mark, '✕')
  assert.equal(b.featureState(feat({ doing: [], doingCount: 0 }), null, NOW).mark, '-')
  assert.equal(b.featureState(feat({ closedAt: sec(NOW - 60000) }), null, NOW).mark, '✓')
})

test('featureState: 세션 훅 상태 파일(입력 필요·작업 중)이 카드보다 먼저', () => {
  const ai = s => ({ sessions: [{ cwd: '/ws/feat-mail', state: s, kind: null, at: sec(NOW - 30000) }] })
  assert.equal(b.featureState(feat(), ai('needs_input'), NOW).mark, '?')
  assert.equal(b.featureState(feat({ doing: [], doingCount: 0, lastAt: sec(NOW - 3600000) }), ai('working'), NOW).mark, '✻')
  assert.equal(b.featureState(feat(), { sessions: [{ cwd: '/ws/feat-shop', state: 'needs_input', kind: null, at: sec(NOW) }] }, NOW).mark, '✻')
})

test('featureLines: 기능 한 줄(이름·지금 하는 일·진척·분 단위), 오래 끝난 기능 숨김, 많으면 작업 중 접기', () => {
  const [l] = b.featureLines([feat()], null, NOW)
  assert.equal(l.text, '메일함 · 목록 화면 (1/3)')
  assert.equal(l.age, '1분')
  assert.equal(b.featureLines([feat({ closedAt: sec(NOW - 2 * 3600000) })], null, NOW).length, 0)
  const many = Array.from({ length: 9 }, (_, i) => feat({ id: `e${i}`, title: `f${i}` }))
  many.push(feat({ id: 'q', asks: 1 }))
  const ls = b.featureLines(many, null, NOW)
  assert.equal(ls[0].mark, '?')
  assert.ok(ls.some(x => x.folded === true && /작업 중 9개/.test(x.text)))
  assert.equal(b.featureCounts(ls), '입력 필요 1 / 작업 9')
})

const NAMES = ['가', '나', '다', '라', '마', '바', '사']
const stageOf = (idx, o = {}) => ({ key: `k${idx}`, name: NAMES[idx], idx, total: NAMES.length, names: NAMES, ...o })

test('featureLines: 단계 있는 기능은 줄 앞에 7칸 띠와 지금 단계 이름, 단계 없는 기능은 글자 그대로', () => {
  const [plain] = b.featureLines([feat()], null, NOW)
  const [l] = b.featureLines([feat({ stage: stageOf(3), next: { who: 'ai', why: '라 진행' } })], null, NOW)
  assert.equal(l.text, '■■■◆□□□ 라 · 메일함 · 목록 화면 (1/3)')
  assert.equal(plain.text, '메일함 · 목록 화면 (1/3)')
  assert.equal(b.featureLines([feat({ stage: null, next: null })], null, NOW)[0].text, plain.text)
  assert.equal(b.stageBand(stageOf(0)), '◆□□□□□□')
  assert.equal(b.stageBand(stageOf(6)), '■■■■■■◆')
  assert.equal(b.stageBand(null), undefined)
})

test('featureLines: 사용자 차례(계획 승인·검수 대기)는 ? 표시와 설명이 줄에 나옴', () => {
  const plan = feat({ id: 'p', title: '우편', stage: stageOf(2), next: { who: 'user', why: '계획 승인 대기' } })
  const [l] = b.featureLines([feat(), plan], null, NOW)
  assert.equal(l.mark, '?')
  assert.equal(l.text, '■■◆□□□□ 다 · 우편 · 계획 승인 대기 (1/3)')
  // 검수 대기는 기능 카드가 닫혀 있어도(오래 안 봐도) 사용자 차례라 계속 보임
  const rev = feat({ id: 'r', stage: stageOf(5), next: { who: 'user', why: '검수 통과 답 대기' }, closedAt: sec(NOW - 5 * 3600000) })
  const [r] = b.featureLines([rev], null, NOW)
  assert.equal(r.mark, '?')
  assert.match(r.text, /검수 통과 답 대기/)
  assert.equal(b.featureCounts(b.featureLines([plan], null, NOW)), '입력 필요 1 / 작업 0')
})

test('detailText: 기능마다 전체 단계 이름 띠와 다음 차례 설명, 단계 없는 기능은 한 줄 그대로', () => {
  const a = auto(0, { sources: { board: { ok: true, err: null, at: sec(NOW), stale: false, value: { counts: {}, doing: [], more: 0, blocked: [],
    features: [feat({ stage: stageOf(3), next: { who: 'ai', why: '라 진행' } }), feat({ id: 'u', title: '우편', stage: stageOf(2), next: { who: 'user', why: '계획 승인 대기' } }), feat({ id: 'o', title: '옛' })] } } } })
  const t = b.detailText(a, NOW)
  assert.match(t, /- 메일함 \(1\/3\) e-1\n {4}단계: 가 · 나 · 다 · \[라\] · 마 · 바 · 사\n {4}다음 차례: AI — 라 진행/)
  assert.match(t, /다음 차례: 내 차례 — 계획 승인 대기/)
  assert.match(t, /- 옛 \(1\/3\) o\n {4}- 목록 화면/)
})

test('problemLines: 있을 때만, 수집 끊김·멈춤 의심·막힌 카드·CI 실패·디스크 부족', () => {
  assert.deepEqual(b.problemLines(auto(0), okBanner, [], NOW), [])
  const a = auto(0, { sources: {
    board: { ok: true, err: null, at: sec(NOW), stale: false, value: { counts: {}, doing: [], more: 0, blocked: [card({ id: 'x', title: '막힘' })] } },
    gh: { ok: true, err: null, at: sec(NOW), stale: false, value: { repos: [{ repo: 'o/r', open: 2, ciFail: 1 }], open: 2, ciFail: 1 } },
    idle: { ok: true, err: null, at: sec(NOW), stale: false, value: { disk: { freeGB: 5, usedPct: 98, minGB: 20, warn: true } } },
  } })
  const stuck = b.featureLines([feat({ lastAt: sec(NOW - 30 * 60000) })], null, NOW)
  const ps = b.problemLines(a, { level: 'stale', text: '⚠️ 데이터 5분 전 — 자동 수집 멈춤' }, stuck, NOW)
  assert.deepEqual(ps.map(p => p.key.split(':')[1]), ['collect', 'stuck', 'blocked', 'ci', 'disk'])
  assert.equal(ps[0].text, '데이터 5분 전 — 자동 수집 멈춤')
})

test('headerLine: 칸별 개수·수집 시각, 낡으면 stale', () => {
  const h = b.headerLine({ problem: 1, ask: 2, todo: 0, ai: 3 }, okBanner, NOW - 2 * 60000, NOW)
  assert.equal(h.text, '문제 1 / 답할 것 2 / 할 일 0 / AI 3 · 수집 2분 전')
  assert.equal(h.stale, false)
  assert.equal(b.headerLine({ problem: 0, ask: 0, todo: 0, ai: 0 }, { level: 'stale', text: 'x' }, NOW, NOW).stale, true)
})

test('pickNotify: 첫 회차는 기록만, 새 항목만, 같은 항목 재전송 없음, 시간당 상한·묶음', () => {
  const it = k => ({ key: k, text: k, head: 'h' })
  let r = b.pickNotify([it('a')], {}, [], NOW, true)
  assert.equal(r.send.length, 0)
  r = b.pickNotify([it('a'), it('b')], r.seen, r.sent, NOW + 1000, false)
  assert.deepEqual(r.send.map(x => x.text), ['b'])
  const again = b.pickNotify([it('a'), it('b')], r.seen, r.sent, NOW + 2000, false)
  assert.equal(again.send.length, 0)
  const later = b.pickNotify([it('a')], r.seen, r.sent, NOW + 31 * 60000, false)
  assert.deepEqual(later.send.map(x => x.text), ['a'])
  const burst = b.pickNotify(['p', 'q', 'r', 's', 't', 'u', 'v'].map(it), {}, [NOW - 1000, NOW - 2000], NOW, false)
  assert.equal(burst.send.length, 3)
  assert.match(burst.send[2].text, /새 항목 5개/)
  assert.equal(b.pickNotify([it('z')], {}, burst.sent, NOW + 1, false).send.length, 0)
})

test('detailText: 뺀 참고 정보를 슬래시 명령 글로(기능별 진행 카드 담당·원료 상태·gh-state 자리)', () => {
  const a = auto(0, { sources: { board: { ok: true, err: null, at: sec(NOW), stale: false, value: { counts: {}, doing: [], more: 0, features: [feat()] } } } })
  const t = b.detailText(a, NOW)
  assert.match(t, /- 목록 화면 · w1 · 1분/)
  assert.match(t, /gh-state.json: 없음 → 기존 gh 원료 사용/)
  assert.match(t, /## 원료 상태/)
})

const agent = o => ({ dispatch: 'd', name: '[LRM-1] 작업', hub: 'bugfix', agent: 'claude', model: 'claude-opus-5-5', ...o })
const hhmm = s => { const d = new Date(s * 1000); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` }

test('workerLines: 도는 워커(경과) → 끝난 워커(✅·❌·⏹, 끝난 시각), 모델 claude- 접두 생략', () => {
  const v = { running: [agent({ dispatch: 'r1', startedAt: sec(NOW - 25 * 60000) }), agent({ dispatch: 'r2', hub: null, agent: 'codex', model: null, startedAt: null })],
    runningMore: 0, windowMin: 60, complete: true,
    finished: [agent({ dispatch: 'f1', status: 'succeeded', finishedAt: sec(NOW - 5 * 60000) }), agent({ dispatch: 'f2', status: 'failed', model: 'gpt-6-astra', finishedAt: sec(NOW - 40 * 60000) }),
      agent({ dispatch: 'f3', status: 'stopped', finishedAt: sec(NOW - 50 * 60000) })] }
  const ls = b.workerLines(v, NOW)
  assert.deepEqual(ls.map(l => l.mark), ['▶', '▶', '✅', '❌', '⏹'])
  assert.equal(ls[0].text, '[LRM-1] 작업 · bugfix · opus-5-5')
  assert.equal(ls[0].age, '경과 25분')
  assert.equal(ls[1].text, '[LRM-1] 작업 · codex')
  assert.equal(ls[1].age, '작업 중')
  assert.equal(ls[2].age, `${hhmm(sec(NOW - 5 * 60000))} 끝`)
  assert.equal(ls[3].text, '[LRM-1] 작업 · bugfix · gpt-6-astra')
  assert.equal(b.workerCounts(v), '워커 실행 2 · 60분 안 끝남 3(실패 1)')
})

test('workerLines: workerRows(6) 넘으면 5줄 + 외 N개(수집기가 자른 runningMore 포함), 원료 없으면 빈 배열', () => {
  const run = Array.from({ length: 4 }, (_, i) => agent({ dispatch: `r${i}`, startedAt: sec(NOW) }))
  const fin = Array.from({ length: 4 }, (_, i) => agent({ dispatch: `f${i}`, status: 'succeeded', finishedAt: sec(NOW) }))
  const ls = b.workerLines({ running: run, runningMore: 2, finished: fin, windowMin: 60, complete: true }, NOW)
  assert.equal(ls.length, b.PANEL_CONFIG.workerRows)
  assert.deepEqual(ls.slice(0, 4).map(l => l.mark), ['▶', '▶', '▶', '▶'])
  assert.equal(ls.at(-1).text, '외 5개 (/board-detail)')
  assert.equal(b.workerLines({ running: run.slice(0, 2), runningMore: 0, finished: fin.slice(0, 4), windowMin: 60, complete: true }, NOW).length, 6)
  assert.deepEqual(b.workerLines(undefined, NOW), [])
  assert.equal(b.workerCounts(null), '')
})

test('detailText: 워커 줄은 상한 없이 전부', () => {
  const run = Array.from({ length: 8 }, (_, i) => agent({ dispatch: `r${i}`, name: `w${i}`, startedAt: sec(NOW) }))
  const t = b.detailText({ version: 1, updatedAt: sec(NOW), sources: { agents: { ok: true, err: null, at: sec(NOW), stale: false, value: { running: run, runningMore: 0, finished: [], windowMin: 60, complete: true } } } }, NOW)
  assert.match(t, /## 워커 \(워커 실행 8 · 60분 안 끝남 0\)/)
  assert.match(t, /- ▶ w7 · bugfix · opus-5-5 · 경과 방금/)
})

// ---- 11-17 에픽 하위 작업 펼치기 ----
test('parseEpicView: 없음·깨짐·모양 다름은 기본값(전체 펼침), 정상 값은 그대로', () => {
  assert.deepEqual(b.parseEpicView(undefined), { all: true, epics: {} })
  assert.deepEqual(b.parseEpicView('{broken'), { all: true, epics: {} })
  assert.deepEqual(b.parseEpicView('null'), { all: true, epics: {} })
  assert.deepEqual(b.parseEpicView('{"all":false,"epics":{"a":true,"b":"x"}}'), { all: false, epics: { a: true } })
})

test('applyEpicToggle: on·off·반전·에픽별 반전·모호/없는 id 오류, 반복 실행 안전', () => {
  const v0 = b.DEFAULT_EPIC_VIEW
  const ids = ['lrm-q5o', 'lrm-abc']
  assert.deepEqual(b.applyEpicToggle(v0, 'off', ids).view, { all: false, epics: {} })
  assert.deepEqual(b.applyEpicToggle(b.applyEpicToggle(v0, 'off', ids).view, 'off', ids).view, { all: false, epics: {} })
  assert.deepEqual(b.applyEpicToggle(v0, '', ids).view, { all: false, epics: {} })
  const one = b.applyEpicToggle(v0, 'lrm-q5o', ids).view
  assert.equal(b.epicOpen(one, 'lrm-q5o'), false)
  assert.equal(b.epicOpen(one, 'lrm-abc'), true)
  assert.equal(b.epicOpen(b.applyEpicToggle(one, 'q5o', ids).view, 'lrm-q5o'), true) // 접미어로도 지정
  assert.match(b.applyEpicToggle(v0, 'zzz', ids).error, /없음/)
  assert.match(b.applyEpicToggle(v0, 'lrm', ids).error, /여러/)
  assert.deepEqual(b.applyEpicToggle(b.applyEpicToggle(v0, 'lrm-q5o', ids).view, 'on', ids).view, { all: true, epics: {} })
})

test('epicBar: 비율·0 전체는 빈 문자열(n/m 은 제목 끝에만)·초과 보정', () => {
  assert.equal(b.epicBar(2, 4, 8), '▰▰▰▰▱▱▱▱')
  assert.equal(b.epicBar(0, 0, 4), '')
  assert.equal(b.epicBar(9, 4, 4), '▰▰▰▰')
})

test('kidLines: 상태 표시·담당·하위 개수, 상한 넘으면 외 N개, 없으면 빈 배열', () => {
  const kid = (i, st, extra = {}) => ({ id: `k${i}`, title: `일${i}`, st, who: null, at: sec(NOW - 5 * 60000), subs: 0, ...extra })
  const ls = b.kidLines([kid(1, 'doing', { who: 'w-1', subs: 2 }), kid(2, 'done'), kid(3, 'todo')], NOW)
  assert.deepEqual(ls.map(l => l.mark), ['◐', '✓', '○'])
  assert.equal(b.kidLines([kid(9, 'blocked')], NOW)[0].mark, '✕') // 2칸 폭 이모지 대신 1칸 기호
  assert.equal(b.kidLines([kid(8, 'todo', { title: '가'.repeat(40) })], NOW)[0].text, `${'가'.repeat(16)}…`)
  assert.equal(ls[0].text, '일1 · w-1 · 하위 2')
  assert.equal(ls[0].age, '5분')
  const many = Array.from({ length: 11 }, (_, i) => kid(i, 'todo'))
  const cut = b.kidLines(many, NOW, { ...b.PANEL_CONFIG, epicKidsMax: 3 })
  assert.equal(cut.length, 4)
  assert.equal(cut[3].text, '외 8개')
  assert.deepEqual(b.kidLines(undefined, NOW), [])
})

// 패널 폭별 줄 수: row 와 같은 배치(기호 3칸 + 제목 칸 + 1칸 여백 + 꼬리). 한글·기호 2칸 폭으로 셈
const cells = t => [...t].reduce((n, c) => n + (c.codePointAt(0) > 0x2e80 ? 2 : 1), 0)
const wrapRows = (text, col) => Math.max(1, Math.ceil(cells(text) / col))
const rowCount = (text, tail, width) => wrapRows(text, width - 3 - (tail === '' ? 0 : cells(tail) + 1))
const longEpic = { id: 'e1', title: '구조 개선: 기능 팀 구조 전환과 결정 카드 정리', slug: null, done: 13, total: 22, doing: [], doingCount: 0, blocked: 0, asks: 0, lastAt: 0, closedAt: null, p: 0,
  kids: Array.from({ length: 12 }, (_, i) => ({ id: `k${i}`, title: `하위 작업 제목이 꽤 길어서 한 줄을 넘는 경우 ${i}`, st: 'todo', who: 'w-epicview', at: 0, subs: 0 })) }

for (const width of [40, 60, 100]) {
  test(`에픽 줄 폭 ${width}: 막대·n/m 이 꼬리에 없어 제목 줄 수가 기존과 같고, 막대는 한 줄·하위는 상한`, () => {
    const [line] = b.featureLines([longEpic], { sessions: [] }, NOW)
    assert.equal((line.text.match(/\(13\/22\)/g) ?? []).length, 1) // n/m 한 곳
    const rows = b.epicRows(longEpic, true, NOW)
    assert.ok(!/\d+\/\d+/.test(rows.bar))
    assert.equal(rowCount(rows.bar, '', width), 1)
    assert.equal(rows.kids.length, b.PANEL_CONFIG.epicKidsMax + 1) // 상한 + 외 N개
    assert.equal(rows.kids.at(-1).text, `외 ${12 - b.PANEL_CONFIG.epicKidsMax}개`)
    // 제목 16자(한글 32칸) 한도: 폭 60 이상 한 줄, 폭 40 은 두 줄 이내(기존 무제한 제목은 3줄 이상)
    for (const k of rows.kids) assert.ok(rowCount(`  ${k.text}`, k.age, width) <= (width >= 60 ? 1 : 2))
  })
}

// heartbeat·증거 둘째 줄: 진행 중 카드만, 오래됨이면 ⚠, 폭 40·60·100 에서 한 줄
const doingKid = (extra = {}) => ({ id: 'k1', title: '가'.repeat(40), st: 'doing', who: 'w-heartbeat-long-name', at: sec(NOW - 2 * 60000), subs: 3, beatAt: sec(NOW - 5 * 60000), ev: 'ok', ...extra })

test('kidBeat: 진행 중만, 기준(beatStaleMin) 이상이면 ⚠·warn, 증거 상태 문구', () => {
  const lim = b.PANEL_CONFIG.beatStaleMin
  assert.equal(b.kidBeat(doingKid({ st: 'todo' }), NOW), undefined)
  assert.equal(b.kidBeat(doingKid({ st: 'done' }), NOW), undefined)
  assert.deepEqual(b.kidBeat(doingKid(), NOW), { text: '갱신 5분 · 증거 ✓', warn: false })
  const old = b.kidBeat(doingKid({ beatAt: sec(NOW - lim * 60000), ev: 'none' }), NOW)
  assert.deepEqual(old, { text: `갱신 ${lim}분 ⚠ · 증거 없음`, warn: true })
  assert.equal(b.kidBeat(doingKid({ beatAt: sec(NOW - (lim - 1) * 60000) }), NOW).warn, false)
  assert.equal(b.kidBeat(doingKid({ ev: 'stale' }), NOW).text, '갱신 5분 · 증거 낡음')
  assert.equal(b.kidBeat(doingKid({ ev: 'unk' }), NOW).text, '갱신 5분 · 증거 ?')
  assert.equal(b.BEAT_STALE_MIN, lim) // 오래됨 기준은 PANEL_CONFIG 한 곳
})

test('kidBeat: 옛 수집 파일(beatAt·ev 없음)은 마지막 갱신으로 대체하고 증거 없음', () => {
  const k = { id: 'k', title: 't', st: 'doing', who: null, at: sec(NOW - 90 * 60000), subs: 0 }
  assert.deepEqual(b.kidBeat(k, NOW), { text: '갱신 1시간 ⚠ · 증거 없음', warn: true })
  assert.match(b.kidBeat({ ...k, at: null }, NOW).text, /^갱신 \? ⚠/) // 시각을 모르면 오래됨으로 봄
})

for (const width of [40, 60, 100]) {
  test(`하위 둘째 줄 폭 ${width}: 가장 긴 경우에도 한 줄, 진행 중이 아닌 카드엔 없음`, () => {
    const worst = [doingKid({ beatAt: sec(NOW - 99 * 3600000), ev: 'stale' }), doingKid({ beatAt: null, at: null, ev: 'unk' }), doingKid({ ev: 'none', beatAt: sec(NOW - 40 * 60000) })]
    const todo = { ...doingKid(), st: 'todo' }
    const ls = b.kidLines([...worst, todo], NOW)
    for (const l of ls.slice(0, 3)) assert.ok(rowCount(`  ${l.sub}`, '', width) === 1, `${width}칸: ${l.sub}`)
    assert.equal(ls[3].sub, undefined)
    // 첫 줄: 한글 전각 16자 제목 + 담당 상한 + 하위 N 의 최악 조합. 담당을 12자로 잘라 폭 40·60 에서도 2줄 이내(자르기 전엔 3줄)
    for (const l of ls.slice(0, 3)) assert.ok(rowCount(`  ${l.text}`, l.age, width) <= (width >= 100 ? 1 : 2), `${width}칸: ${l.text}`)
    assert.ok(!ls[0].text.includes('w-heartbeat-long-name'))
  })
}

test('epicRows: 하위 0 이면 막대·표식 없음(기존 한 줄 유지), 접힘이면 막대만', () => {
  assert.equal(b.epicRows({ ...longEpic, total: 0, kids: [] }, true, NOW).bar, undefined)
  const folded = b.epicRows(longEpic, false, NOW)
  assert.match(folded.bar, /^▸ /)
  assert.deepEqual(folded.kids, [])
})
