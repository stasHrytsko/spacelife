/**
 * SpaceLife MIS bridge: Google Sheets as the clinic booking system.
 *
 * The demo server (Vercel) cannot write to your Google Drive by itself. This script runs as you and is the only
 * writer: it books and cancels under a lock, so two visitors can never get the same slot.
 *
 *   data   -> slots (today .. +21 days), active bookings, patients, doctor routing, knowledge-base docs
 *   book   -> slot must be free; appends a row to "Bookings", marks the slot "booked" (struck through in the sheet)
 *   cancel -> booking ID + the same phone; marks the booking "cancelled", frees the slot
 *   log    -> appends one row per demo turn (tokens, cost in $, outcome) to the "logs" sheet
 *   logstats -> per-dialogue totals from "logs" (the calculator averages them)
 *
 * Setup (once): paste this file, run setup(), deploy as Web app (Execute as: Me, Who has access: Anyone),
 * then put the Web app URL and the token printed by setup() into Vercel env: MIS_WEBAPP_URL, MIS_WEBAPP_TOKEN.
 * setup() also installs a daily trigger that keeps the schedule 3 weeks ahead.
 */

const CFG = {
  slots: '18Sf7RfTIVnbAVLuuLPH-kkyGwTc6xfknZZuidaRwe2A',
  bookings: '1dpvwwmfbhD0PtHfcPM10WuuBWTXbhA2Sdfoef2NGzoA',
  patients: '1LqZC-3ylKi52pSoVypKLZYncEq8_A64b8HKZ2KWELcQ',
  doctors: '1HN1xeYlx-vd6FbtU-QFidwACu4JnNTGyr_TnGaqBEGE',
  logs: '141tG4do4bh87yQWEKBSkHUb4aAiB19X0q6atLqUME2Q',
  kb: {
    '01_clinic_and_branches.md': '1EN-4wZx1onYFf_Vy5VGZ8Qcogw1Nufi9bsBQ-TmZG5g',
    '02_services_and_prices.md': '1hvz4u2Qe-dnHz3ObP7S0VY_nE_vPvXuxHIhfhXesRt8',
    '03_preparation_rules.md': '1qEbnYa-jJ9MvteKRqcnNPE3Pok7k4zIWkprvYCuZ1IM',
  },
  tz: 'Europe/Kyiv',
  horizonDays: 21,   // schedule is kept this many days ahead
  keepPastDays: 30,  // older schedule rows are deleted by the daily job
};

const BOOKING_COLS = ['booking_id', 'slot_id', 'service', 'patient_name', 'patient_phone', 'status',
  'date', 'time', 'doctor_id', 'branch', 'created_at', 'cancelled_at'];

// ---------------- web app ----------------

function doPost(e) {
  let req = {};
  try { req = JSON.parse((e && e.postData && e.postData.contents) || '{}'); } catch (err) { return out_({ ok: false, error: 'BAD_JSON' }); }
  const token = PropertiesService.getScriptProperties().getProperty('TOKEN');
  if (!token || req.token !== token) return out_({ ok: false, error: 'UNAUTHORIZED' });
  try {
    if (req.action === 'data') return out_(getData_());
    if (req.action === 'book') return out_(book_(req.args || {}));
    if (req.action === 'cancel') return out_(cancel_(req.args || {}));
    if (req.action === 'log') return out_(log_(req.args || {}));
    if (req.action === 'logstats') return out_(logStats_());
    return out_({ ok: false, error: 'UNKNOWN_ACTION' });
  } catch (err) {
    return out_({ ok: false, error: 'MIS_ERROR', message: String(err) });
  }
}

function doGet() {
  return out_({ ok: true, service: 'spacelife-mis', hint: 'POST {token, action}' });
}

function out_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}

// ---------------- helpers ----------------

function sheet_(id) { return SpreadsheetApp.openById(id).getSheets()[0]; }

function table_(sh) {
  const vals = sh.getDataRange().getDisplayValues();
  const head = (vals.shift() || []).map(h => String(h).trim().toLowerCase());
  const col = {}; head.forEach((h, i) => { if (h) col[h] = i; });
  return { head, col, rows: vals };
}

function today_() { return Utilities.formatDate(new Date(), CFG.tz, 'yyyy-MM-dd'); }
function nowHM_() { return Utilities.formatDate(new Date(), CFG.tz, 'HH:mm'); }
function stamp_() { return Utilities.formatDate(new Date(), CFG.tz, 'yyyy-MM-dd HH:mm'); }

function addDays_(iso, n) {
  const d = new Date(iso + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
function weekday_(iso) { return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][new Date(iso + 'T12:00:00Z').getUTCDay()]; }

function normTime_(v, slotId) {
  const s = String(v || '').trim();
  let m = s.match(/(\d{1,2}):(\d{2})/);
  if (m) return ('0' + m[1]).slice(-2) + ':' + m[2];
  if (/^0?\.\d+$/.test(s)) { // a time stored as a fraction of a day
    const mins = Math.round(parseFloat(s) * 1440);
    return ('0' + Math.floor(mins / 60)).slice(-2) + ':' + ('0' + (mins % 60)).slice(-2);
  }
  m = String(slotId || '').match(/-(\d{2})(\d{2})$/); // fallback: <doctor>-MMDD-HHMM
  return m ? m[1] + ':' + m[2] : '';
}
function normDate_(v, slotId) {
  v = String(v || '').trim();
  if (/^\d{5}(\.\d+)?$/.test(v)) { // a date stored as a serial number (days since 1899-12-30)
    const d = new Date(Date.UTC(1899, 11, 30) + Math.floor(+v) * 86400000);
    return d.toISOString().slice(0, 10);
  }
  if (!v && slotId) {
    const m = String(slotId).match(/-(\d{2})(\d{2})-\d{4}$/);
    if (m) return today_().slice(0, 4) + '-' + m[1] + '-' + m[2];
  }
  let m = v.match(/^(\d{4})-(\d{2})-(\d{2})/); if (m) return m[0];
  m = v.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/); // en_US display M/D/YYYY
  if (m) return m[3] + '-' + ('0' + m[1]).slice(-2) + '-' + ('0' + m[2]).slice(-2);
  m = v.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/);
  if (m) return m[3] + '-' + ('0' + m[2]).slice(-2) + '-' + ('0' + m[1]).slice(-2);
  return v;
}
function branch_(v) { v = String(v || '').toLowerCase(); return (v.indexOf('left') >= 0 || v.indexOf('лів') >= 0) ? 'left_bank' : 'center'; }
function phone9_(p) { const d = String(p || '').replace(/\D/g, ''); return d.slice(-9); }

function routing_() {
  const t = table_(sheet_(CFG.doctors)); const out = {};
  t.rows.forEach(r => {
    const id = String(r[t.col['doctor_id']] || '').trim(); if (!id) return;
    String(r[t.col['services']] || '').split(/[,;\s]+/).filter(Boolean).forEach(s => { (out[s] = out[s] || []).push(id); });
  });
  return out;
}

// ---------------- data ----------------

function getData_() {
  const today = today_(), until = addDays_(today, CFG.horizonDays);
  const st = table_(sheet_(CFG.slots)), c = st.col;
  const slots = [];
  st.rows.forEach(r => {
    const date = normDate_(r[c['date']], r[c['slot_id']]);
    if (!date || date < today || date > until) return;
    slots.push({ slot_id: r[c['slot_id']], resource_id: r[c['doctor_id']], branch: branch_(r[c['branch']]),
      date: date, time: normTime_(r[c['time']], r[c['slot_id']]), free: String(r[c['status']]).trim().toLowerCase() === 'free' });
  });

  const bt = table_(sheet_(CFG.bookings)), b = bt.col;
  const bookings = bt.rows.filter(r => r[b['booking_id']] && String(r[b['status']]).toLowerCase() === 'active')
    .map(r => ({ booking_id: r[b['booking_id']], slot_id: r[b['slot_id']], service: r[b['service']],
      patient_name: r[b['patient_name']], patient_phone: r[b['patient_phone']], status: 'active' }));

  const pt = table_(sheet_(CFG.patients)), p = pt.col;
  const patients = pt.rows.filter(r => r[p['full_name']] && r[p['phone']])
    .map(r => ({ patient_id: r[p['patient_id']], full_name: r[p['full_name']], birth_date: normDate_(r[p['birth_date']]),
      phone: r[p['phone']], pediatrician: String(r[p['pediatrician']] || '').toLowerCase(), notes: r[p['notes']] || '' }));

  const kb = {}, kbErrors = [];
  Object.keys(CFG.kb).forEach(name => {
    try {
      const res = UrlFetchApp.fetch('https://docs.google.com/document/d/' + CFG.kb[name] + '/export?format=md',
        { headers: { Authorization: 'Bearer ' + ScriptApp.getOAuthToken() }, muteHttpExceptions: true });
      if (res.getResponseCode() === 200) kb[name] = res.getContentText(); else kbErrors.push(name + ': HTTP ' + res.getResponseCode());
    } catch (err) { kbErrors.push(name + ': ' + err); }
  });

  return { ok: true, today: today, now: nowHM_(), slots: slots, bookings: bookings, patients: patients,
    service_resources: routing_(), kb: kb, kb_errors: kbErrors };
}

// ---------------- writes ----------------

function book_(a) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(15000)) return { ok: false, error: 'MIS_BUSY', message: 'Booking system is busy, try again.' };
  try {
    const sh = sheet_(CFG.slots), st = table_(sh), c = st.col;
    const i = st.rows.findIndex(r => r[c['slot_id']] === a.slot_id);
    if (i < 0) return { ok: false, error: 'SLOT_NOT_FOUND' };
    const row = st.rows[i];
    const date = normDate_(row[c['date']], a.slot_id), time = normTime_(row[c['time']], a.slot_id), doc = row[c['doctor_id']];
    const routing = routing_();
    if (!routing[a.service] || routing[a.service].indexOf(doc) < 0) return { ok: false, error: 'SERVICE_NOT_AVAILABLE_IN_SLOT' };
    if (date < today_() || (date === today_() && time <= nowHM_())) return { ok: false, error: 'SLOT_IN_PAST' };
    if (String(row[c['status']]).trim().toLowerCase() !== 'free') return { ok: false, error: 'SLOT_TAKEN', message: 'Slot is already taken.' };

    const bs = sheet_(CFG.bookings); ensureBookingCols_(bs);
    const bt = table_(bs), b = bt.col, ph = phone9_(a.patient_phone);
    for (const r of bt.rows) {
      if (String(r[b['status']]).toLowerCase() !== 'active' || phone9_(r[b['patient_phone']]) !== ph || r[b['service']] !== a.service) continue;
      let d = normDate_(r[b['date']]);
      if (!d) { const s = st.rows.find(x => x[c['slot_id']] === r[b['slot_id']]); d = s ? normDate_(s[c['date']]) : ''; }
      if (d === date) return { ok: false, error: 'DUPLICATE_BOOKING', message: 'Patient already has this service on this day.',
        existing_booking_id: r[b['booking_id']] };
    }
    let max = 2000;
    bt.rows.forEach(r => { const m = String(r[b['booking_id']] || '').match(/^B-(\d+)$/); if (m) max = Math.max(max, +m[1]); });
    const id = 'B-' + (max + 1);
    const rec = { booking_id: id, slot_id: a.slot_id, service: a.service, patient_name: a.patient_name || '',
      patient_phone: a.patient_phone || '', status: 'active', date: date, time: time, doctor_id: doc,
      branch: row[c['branch']], created_at: stamp_(), cancelled_at: '' };
    const head = bs.getRange(1, 1, 1, bs.getLastColumn()).getDisplayValues()[0].map(h => String(h).trim().toLowerCase());
    // write as plain text: appendRow would let Sheets "recognise" values (drops the + of a phone, 09:30 -> 9:30)
    const at = bs.getLastRow() + 1;
    bs.getRange(at, 1, 1, head.length).setNumberFormat('@').setValues([head.map(h => (h in rec ? String(rec[h]) : ''))]);

    sh.getRange(i + 2, c['status'] + 1).setValue('booked');
    if (c['booking_id'] !== undefined) sh.getRange(i + 2, c['booking_id'] + 1).setValue(id);
    SpreadsheetApp.flush();
    return { ok: true, booking_id: id, date: date, time: time, branch: branch_(row[c['branch']]), resource_id: doc };
  } finally { lock.releaseLock(); }
}

function cancel_(a) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(15000)) return { ok: false, error: 'MIS_BUSY', message: 'Booking system is busy, try again.' };
  try {
    const bs = sheet_(CFG.bookings); ensureBookingCols_(bs);
    const bt = table_(bs), b = bt.col;
    const i = bt.rows.findIndex(r => r[b['booking_id']] === a.booking_id && String(r[b['status']]).toLowerCase() === 'active');
    if (i < 0) return { ok: false, error: 'BOOKING_NOT_FOUND' };
    if (phone9_(bt.rows[i][b['patient_phone']]) !== phone9_(a.patient_phone)) return { ok: false, error: 'PHONE_MISMATCH' };
    bs.getRange(i + 2, b['status'] + 1).setValue('cancelled');
    if (b['cancelled_at'] !== undefined) bs.getRange(i + 2, b['cancelled_at'] + 1).setNumberFormat('@').setValue(stamp_());

    const sh = sheet_(CFG.slots), st = table_(sh), c = st.col;
    const j = st.rows.findIndex(r => r[c['slot_id']] === bt.rows[i][b['slot_id']]);
    if (j >= 0) {
      sh.getRange(j + 2, c['status'] + 1).setValue('free');
      if (c['booking_id'] !== undefined) sh.getRange(j + 2, c['booking_id'] + 1).setValue('');
    }
    SpreadsheetApp.flush();
    return { ok: true, booking_id: a.booking_id, status: 'cancelled' };
  } finally { lock.releaseLock(); }
}

function ensureBookingCols_(bs) {
  const head = bs.getRange(1, 1, 1, Math.max(bs.getLastColumn(), 1)).getDisplayValues()[0].map(h => String(h).trim().toLowerCase());
  const missing = BOOKING_COLS.filter(h => head.indexOf(h) < 0);
  if (missing.length) bs.getRange(1, head.filter(Boolean).length + 1, 1, missing.length).setValues([missing]);
}

// ---------------- schedule upkeep (daily trigger) ----------------

/** Daily upkeep of the schedule sheet (also run by setup()):
 *  - every day from today to +horizonDays exists: a missing day copies the same weekday from the nearest week
 *    that has it (earlier first, then later). Slots visitors booked come back as free; template "booked" stays.
 *  - every active booking has its slot marked "booked" with its booking_id (struck through in the sheet)
 *  - rows older than keepPastDays are dropped; dates/times are normalised to text; rows sorted by date, time.
 */
function extendSchedule() {
  const lock = LockService.getScriptLock(); lock.waitLock(30000);
  try {
    const sh = sheet_(CFG.slots);
    let st = table_(sh);
    if (st.col['booking_id'] === undefined) {
      sh.getRange(1, st.head.filter(Boolean).length + 1).setValue('booking_id');
      st = table_(sh);
    }
    const c = st.col, width = st.head.filter(Boolean).length, today = today_();
    let rows = st.rows.filter(r => r[c['slot_id']]).map(r => {
      const nr = r.slice(0, width);
      nr[c['date']] = normDate_(r[c['date']], r[c['slot_id']]); nr[c['time']] = normTime_(r[c['time']], r[c['slot_id']]);
      return nr;
    });
    const byDate = {};
    rows.forEach(r => { (byDate[r[c['date']]] = byDate[r[c['date']]] || []).push(r); });

    let added = 0;
    for (let k = 0; k <= CFG.horizonDays; k++) {
      const d = addDays_(today, k);
      if (byDate[d] || weekday_(d) === 'Sun') continue;
      let src = null;
      for (const w of [-7, 7, -14, 14, 21, -21]) { if (byDate[addDays_(d, w)]) { src = byDate[addDays_(d, w)]; break; } }
      if (!src) continue;
      byDate[d] = src.map(r => {
        const nr = r.slice(); const t = r[c['time']];
        nr[c['date']] = d; if (c['weekday'] !== undefined) nr[c['weekday']] = weekday_(d);
        nr[c['slot_id']] = r[c['doctor_id']] + '-' + d.slice(5, 7) + d.slice(8, 10) + '-' + t.replace(':', '');
        nr[c['status']] = r[c['booking_id']] ? 'free' : r[c['status']];
        nr[c['booking_id']] = '';
        return nr;
      });
      rows = rows.concat(byDate[d]); added += byDate[d].length;
    }

    const cutoff = addDays_(today, -CFG.keepPastDays);
    const before = rows.length;
    rows = rows.filter(r => r[c['date']] >= cutoff);
    const removed = before - rows.length;

    const bt = table_(sheet_(CFG.bookings)), b = bt.col, idx = {};
    rows.forEach((r, n) => { idx[r[c['slot_id']]] = n; });
    bt.rows.forEach(r => {
      if (String(r[b['status']]).toLowerCase() !== 'active') return;
      const n = idx[r[b['slot_id']]]; if (n === undefined) return;
      rows[n][c['status']] = 'booked'; rows[n][c['booking_id']] = r[b['booking_id']];
    });

    rows.sort((x, y) => (x[c['date']] + x[c['time']] + x[c['doctor_id']]).localeCompare(y[c['date']] + y[c['time']] + y[c['doctor_id']]));
    const last = Math.max(sh.getLastRow(), 2);
    sh.getRange(2, 1, last - 1, width).clearContent();
    if (sh.getMaxRows() < rows.length + 1) sh.insertRowsAfter(sh.getMaxRows(), rows.length + 1 - sh.getMaxRows());
    sh.getRange(2, 1, Math.max(rows.length, 1), width).setNumberFormat('@');
    if (rows.length) sh.getRange(2, 1, rows.length, width).setValues(rows);
    SpreadsheetApp.flush();
    Logger.log('extendSchedule: ' + rows.length + ' slots (' + added + ' added, ' + removed + ' old removed)');
  } finally { lock.releaseLock(); }
}

// ---------------- dialogue cost log ----------------

const LOG_COLS = ['at', 'dialogue_id', 'channel', 'model', 'turn', 'input_tokens', 'output_tokens',
  'cache_read_tokens', 'cache_write_tokens', 'cost_usd', 'outcome'];

function log_(a) {
  const sh = sheet_(CFG.logs);
  if (sh.getLastRow() === 0) sh.appendRow(LOG_COLS);
  const n = v => Number(v) || 0;
  sh.appendRow([stamp_(), String(a.dialogue_id || '').slice(0, 40), String(a.channel || ''), String(a.model || ''),
    n(a.turn), n(a.input_tokens), n(a.output_tokens), n(a.cache_read_tokens), n(a.cache_write_tokens),
    n(a.cost_usd), String(a.outcome || '')]);
  return { ok: true };
}

function logStats_() {
  const rows = table_(sheet_(CFG.logs));
  const by = {};
  rows.forEach(r => {
    const id = r.dialogue_id; if (!id) return;
    const d = by[id] || (by[id] = { model: r.model, channel: r.channel, turns: 0, cost: 0, tin: 0, tout: 0, booked: false, handoff: false });
    d.turns += 1; d.cost += Number(r.cost_usd) || 0;
    d.tin += (Number(r.input_tokens) || 0) + (Number(r.cache_read_tokens) || 0) + (Number(r.cache_write_tokens) || 0);
    d.tout += Number(r.output_tokens) || 0;
    if (r.outcome === 'booked') d.booked = true;
    if (r.outcome === 'handoff') d.handoff = true;
  });
  return { ok: true, dialogues: Object.keys(by).map(k => Object.assign({ id: k }, by[k])) };
}

/** Run once by hand: creates the access token and the daily trigger, extends the schedule. */
function setup() {
  const props = PropertiesService.getScriptProperties();
  let token = props.getProperty('TOKEN');
  if (!token) { token = Utilities.getUuid().replace(/-/g, '') + Utilities.getUuid().replace(/-/g, ''); props.setProperty('TOKEN', token); }
  if (!ScriptApp.getProjectTriggers().some(t => t.getHandlerFunction() === 'extendSchedule')) {
    ScriptApp.newTrigger('extendSchedule').timeBased().everyDays(1).atHour(3).inTimezone(CFG.tz).create();
  }
  extendSchedule();
  DriveApp.getFileById(CFG.slots); // asks for Drive access once (needed to read the knowledge-base docs)
  Logger.log('MIS_WEBAPP_TOKEN = ' + token);
}
