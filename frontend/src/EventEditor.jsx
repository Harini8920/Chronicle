import React, { useEffect, useMemo, useRef, useState } from "react";
import { X, Trash2, ChevronUp, ChevronDown, Plus, Eye, CheckCircle2, AlertTriangle, Info, UserPlus } from "lucide-react";
import AuthImage from "./AuthImage.jsx";
import ListEditor from "./ListEditor.jsx";

const CATEGORIES = [
  { id: "banner", label: "Event Banner / Cover Image", single: true,
    hint: "Wide image shown large on the cover page. One image; a new upload replaces the old one." },
  { id: "poster", label: "Event Poster",
    hint: "The official poster. Landscape posters share page 3 with the resource persons; portrait posters get their own page. Add several for extra poster pages." },
  { id: "main_photo", label: "Main Event Photograph", single: true,
    hint: "One large photograph or screenshot at the top of the Event Highlights page." },
  { id: "action_photo", label: "Event-in-Action Photographs",
    hint: "The first two appear side by side on the Highlights page. Any more continue on gallery pages." },
  { id: "gallery", label: "General Photo Gallery",
    hint: "Additional photographs, six per gallery page." },
  { id: "document", label: "Supporting Documents",
    hint: "Certificates, sign-in sheets etc. Images are printed on their own pages." },
];

const EMPTY = {
  title: "", event_date: "", end_date: "", start_time: "", venue: "", registered: "", attended: "",
  participants: "", organized_by: "", academic_year: "", tagline: "", circular_date: "", circular_text: "",
  description: "", objective: "", activities: "", outcomes: "", highlights: "", key_highlights: "",
};

const jparse = (text, fallback = []) => {
  try { const v = JSON.parse(text || ""); return Array.isArray(v) ? v : fallback; } catch { return fallback; }
};

const LEAD_COLS = [
  { key: "role", label: "Role" }, { key: "name", label: "Name" },
  { key: "phone", label: "Phone" }, { key: "designation", label: "Designation / Dept." },
];
const COORD_COLS = [{ key: "name", label: "Name", width: 2 }, { key: "roll", label: "Roll number" }];
const SIG_COLS = [
  { key: "title", label: "Column title" }, { key: "name", label: "Name" },
  { key: "details", label: "Roll no. / designation (one per line)", textarea: true, width: 2 },
];

export default function EventEditor({ api, token, API, editing, profile, onClose, onSaved }) {
  const [form, setForm] = useState(() => ({ ...EMPTY, ...(editing || {}) }));
  const [eventId, setEventId] = useState(editing?.id || null);
  const [assets, setAssets] = useState([]);
  const [persons, setPersons] = useState([]);
  const [queued, setQueued] = useState({});          // category -> [{file,url}]
  const [extra, setExtra] = useState(() => jparse(editing?.extra_sections));
  const [ovr, setOvr] = useState(() => ({
    leadership: jparse(editing?.leadership_override), coordinators: jparse(editing?.coordinators_override),
    signatories: jparse(editing?.signatories_override), copy_to: jparse(editing?.copy_to_override),
  }));
  const [custom, setCustom] = useState(() => ({
    leadership: jparse(editing?.leadership_override).length > 0,
    coordinators: jparse(editing?.coordinators_override).length > 0,
    signatories: jparse(editing?.signatories_override).length > 0,
    copy_to: jparse(editing?.copy_to_override).length > 0,
  }));
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [readiness, setReadiness] = useState(null);
  const [version, setVersion] = useState(0);
  const queuedRef = useRef(queued);
  queuedRef.current = queued;

  const clubDefaults = useMemo(() => ({
    leadership: jparse(profile.leadership), coordinators: jparse(profile.coordinators),
    signatories: jparse(profile.signatories),
    copy_to: jparse(profile.copy_to).map(text => ({ text })),
  }), [profile]);

  useEffect(() => () => {
    Object.values(queuedRef.current).flat().forEach(item => URL.revokeObjectURL(item.url));
  }, []);

  async function loadServerState(id) {
    const [assetRows, personRows] = await Promise.all([
      api(`/events/${id}/assets`), api(`/events/${id}/resource-persons`),
    ]);
    setAssets(assetRows);
    setPersons(personRows.map(p => ({ ...p, key: `s${p.id}`, file: null, fileUrl: "" })));
    setVersion(v => v + 1);
  }

  useEffect(() => {
    if (editing?.id) loadServerState(editing.id).catch(e => setError(e.message));
  }, []);

  const set = key => e => setForm(f => ({ ...f, [key]: e.target.value }));

  // ------------------------------------------------------------ queue files
  function queueFiles(category, fileList, single) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    setQueued(q => {
      const current = single ? [] : q[category] || [];
      if (single) (q[category] || []).forEach(i => URL.revokeObjectURL(i.url));
      const added = (single ? files.slice(0, 1) : files).map(file => ({ file, url: URL.createObjectURL(file) }));
      return { ...q, [category]: [...current, ...added] };
    });
  }
  function unqueue(category, index) {
    setQueued(q => {
      const list = [...(q[category] || [])];
      URL.revokeObjectURL(list[index].url);
      list.splice(index, 1);
      return { ...q, [category]: list };
    });
  }

  // ---------------------------------------------------- existing asset ops
  async function removeAsset(asset) {
    if (!window.confirm(`Remove "${asset.filename}"?`)) return;
    try {
      await api(`/assets/${asset.id}`, { method: "DELETE" });
      await loadServerState(eventId);
    } catch (e) { setError(e.message); }
  }
  async function moveAsset(category, index, delta) {
    const list = assets.filter(a => a.category === category);
    const target = index + delta;
    if (target < 0 || target >= list.length) return;
    const ids = list.map(a => a.id);
    [ids[index], ids[target]] = [ids[target], ids[index]];
    try {
      await api(`/events/${eventId}/assets/reorder`, { method: "POST", body: JSON.stringify({ ids }) });
      await loadServerState(eventId);
    } catch (e) { setError(e.message); }
  }
  async function saveCaption(asset, caption) {
    if (caption === asset.caption) return;
    try {
      await api(`/assets/${asset.id}`, { method: "PUT", body: JSON.stringify({ caption }) });
      setAssets(rows => rows.map(r => (r.id === asset.id ? { ...r, caption } : r)));
    } catch (e) { setError(e.message); }
  }
  async function assignPortrait(asset, personId) {
    try {
      await api(`/assets/${asset.id}`, { method: "PUT", body: JSON.stringify({ resource_person_id: personId ? Number(personId) : null }) });
      await loadServerState(eventId);
    } catch (e) { setError(e.message); }
  }

  // --------------------------------------------------------------- persons
  const updatePerson = (key, patch) => setPersons(rows => rows.map(p => (p.key === key ? { ...p, ...patch } : p)));
  function addPerson() {
    setPersons(rows => [...rows, { key: `n${Date.now()}${rows.length}`, id: null, name: "", roll_number: "",
      department: "", section: "", designation: "", file: null, fileUrl: "", portrait_asset_id: null }]);
  }
  function choosePortrait(key, file) {
    if (!file) return;
    setPersons(rows => rows.map(p => {
      if (p.key !== key) return p;
      if (p.fileUrl) URL.revokeObjectURL(p.fileUrl);
      return { ...p, file, fileUrl: URL.createObjectURL(file) };
    }));
  }

  // ------------------------------------------------------------------ save
  async function uploadFile(file, category, extraFields = {}) {
    const body = new FormData();
    body.append("file", file);
    body.append("event_id", String(extraFields.event_id));
    body.append("kind", category);
    if (extraFields.resource_person_id) body.append("resource_person_id", String(extraFields.resource_person_id));
    const response = await fetch(API + "/api/upload", { method: "POST", headers: { Authorization: `Bearer ${token}` }, body });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || `Unable to upload ${file.name}`);
    return result;
  }

  function payload() {
    const pick = key => (custom[key] ? ovr[key] : []);
    return {
      ...form,
      extra_sections: JSON.stringify(extra.filter(s => (s.heading || s.text || "").trim())),
      leadership_override: JSON.stringify(pick("leadership")),
      coordinators_override: JSON.stringify(pick("coordinators")),
      signatories_override: JSON.stringify(pick("signatories")),
      copy_to_override: JSON.stringify(custom.copy_to ? ovr.copy_to.map(r => r.text).filter(Boolean) : []),
    };
  }

  /** Persists the event, resource persons and queued images. Returns the event id. */
  async function persist() {
    if (!form.title.trim()) throw new Error("Event title is required.");
    const saved = eventId
      ? await api(`/events/${eventId}`, { method: "PUT", body: JSON.stringify(payload()) })
      : await api("/events", { method: "POST", body: JSON.stringify(payload()) });
    const id = saved.id;
    setEventId(id);

    let order = 0;
    for (const p of persons) {
      order += 1;
      if (!p.name.trim()) continue;
      const body = JSON.stringify({ name: p.name, roll_number: p.roll_number, department: p.department,
        section: p.section, designation: p.designation, display_order: order });
      const record = p.id
        ? await api(`/resource-persons/${p.id}`, { method: "PUT", body })
        : await api(`/events/${id}/resource-persons`, { method: "POST", body });
      if (p.file) await uploadFile(p.file, "resource_person", { event_id: id, resource_person_id: record.id });
    }
    for (const category of CATEGORIES) {
      for (const item of queued[category.id] || []) {
        await uploadFile(item.file, category.id, { event_id: id });
      }
    }
    Object.values(queued).flat().forEach(i => URL.revokeObjectURL(i.url));
    persons.forEach(p => p.fileUrl && URL.revokeObjectURL(p.fileUrl));
    setQueued({});
    await loadServerState(id);
    return id;
  }

  async function saveDraft(afterSave) {
    setError(""); setBusy("Saving…");
    try {
      const id = await persist();
      if (afterSave) await afterSave(id);
      return id;
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
    return null;
  }

  async function submitEvent(e) {
    e.preventDefault();
    const id = await saveDraft();
    if (!id) return;
    try {
      await api(`/events/${id}/submit`, { method: "POST" });
      onSaved("Event saved and submitted for approval.");
    } catch (err) { setError(err.message); }
  }

  async function checkReadiness() {
    const id = await saveDraft();
    if (!id) return;
    try { setReadiness(await api(`/events/${id}/readiness`)); } catch (e) { setError(e.message); }
  }

  async function preview() {
    setError("");
    const id = await saveDraft();
    if (!id) return;
    setBusy("Building preview…");
    try {
      const response = await fetch(API + `/api/events/${id}/export/pdf`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Preview failed");
      const url = URL.createObjectURL(await response.blob());
      window.open(url, "_blank");
      setReadiness(await api(`/events/${id}/readiness`));
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  }

  // ---------------------------------------------------------------- render
  function CategoryBox({ category }) {
    const existing = assets.filter(a => a.category === category.id);
    const waiting = queued[category.id] || [];
    return (
      <div className="attachment-section category-box">
        <div className="attachment-heading">
          <h3>{category.label}</h3>
          <p>{category.hint}</p>
        </div>
        <input type="file" accept={category.id === "document" ? "image/*,.pdf,.docx" : "image/png,image/jpeg,image/webp"}
          multiple={!category.single} onChange={e => { queueFiles(category.id, e.target.files, category.single); e.target.value = ""; }} />
        <div className="thumb-grid">
          {existing.map((a, i) => (
            <figure className="thumb" key={a.id}>
              <AuthImage src={a.thumb_url} token={token} API={API} alt={a.filename} version={version} />
              <input className="caption" placeholder="Caption (optional)" defaultValue={a.caption}
                onBlur={e => saveCaption(a, e.target.value)} />
              <div className="thumb-actions">
                {!category.single && <>
                  <button type="button" className="icon-btn" title="Move earlier" onClick={() => moveAsset(category.id, i, -1)}><ChevronUp size={14} /></button>
                  <button type="button" className="icon-btn" title="Move later" onClick={() => moveAsset(category.id, i, 1)}><ChevronDown size={14} /></button>
                </>}
                <button type="button" className="icon-btn danger" title="Remove" onClick={() => removeAsset(a)}><Trash2 size={14} /></button>
              </div>
            </figure>
          ))}
          {waiting.map((item, i) => (
            <figure className="thumb queued" key={item.url}>
              <img src={item.url} alt={item.file.name} />
              <figcaption>New · saves with the event</figcaption>
              <div className="thumb-actions">
                <button type="button" className="icon-btn danger" title="Discard" onClick={() => unqueue(category.id, i)}><X size={14} /></button>
              </div>
            </figure>
          ))}
        </div>
      </div>
    );
  }

  const unassigned = assets.filter(a => a.category === "resource_person" && !a.resource_person_id);
  const savedPersons = persons.filter(p => p.id);

  function OverrideBlock({ name, title, columns, empty, note }) {
    const defaults = clubDefaults[name];
    return (
      <div className="override-block">
        <div className="override-head">
          <b>{title}</b>
          <label className="inline-check">
            <input type="checkbox" checked={custom[name]} onChange={e => {
              const on = e.target.checked;
              setCustom(c => ({ ...c, [name]: on }));
              if (on && !ovr[name].length) setOvr(o => ({ ...o, [name]: defaults.map(r => ({ ...r })) }));
            }} />
            Customize for this event
          </label>
        </div>
        {custom[name]
          ? <ListEditor columns={columns} rows={ovr[name]} empty={empty} onChange={rows => setOvr(o => ({ ...o, [name]: rows }))} />
          : <p className="hint">{defaults.length ? `Using ${defaults.length} entr${defaults.length === 1 ? "y" : "ies"} from Club settings.` : "Nothing set in Club settings yet."} {note}</p>}
      </div>
    );
  }

  return (
    <div className="modal-backdrop">
      <form className="event-modal editor-wide" onSubmit={submitEvent}>
        <div className="modal-head">
          <div>
            <p className="eyebrow">EVENT REPORT</p>
            <h2>{editing ? "Edit event" : "Create event"}</h2>
          </div>
          <button type="button" className="icon-btn" onClick={onClose}><X /></button>
        </div>

        {error && <p className="error">{error}</p>}

        <fieldset className="editor-section">
          <legend>1 · Event details (cover & circular)</legend>
          <div className="form-grid">
            <label>Event name *<input required value={form.title} onChange={set("title")} /></label>
            <label>Venue / platform<input value={form.venue} onChange={set("venue")} placeholder="Google Meet, Main Block…" /></label>
            <label>Date *<input type="date" required value={form.event_date} onChange={set("event_date")} /></label>
            <label>End date (multi-day events)<input type="date" value={form.end_date} onChange={set("end_date")} /></label>
            <label>Time<input value={form.start_time} onChange={set("start_time")} placeholder="6:30 PM – 7:30 PM" /></label>
            <label>Academic year<input value={form.academic_year} onChange={set("academic_year")} placeholder={profile.academic_year || "2026–27"} /></label>
            <label>Registered<input value={form.registered} onChange={set("registered")} /></label>
            <label>Attended<input value={form.attended} onChange={set("attended")} /></label>
            <label>Organized by<input value={form.organized_by} onChange={set("organized_by")} placeholder="AR/VR Club" /></label>
            <label>Circular date<input type="date" value={(form.circular_date || "").slice(0, 10)} onChange={set("circular_date")} /><small>Leave blank for the day before the event.</small></label>
          </div>
          <label className="wide-field">Custom circular paragraph (optional)
            <textarea rows="3" value={form.circular_text} onChange={set("circular_text")} placeholder="Leave blank to use the standard announcement wording." />
          </label>
        </fieldset>

        <fieldset className="editor-section">
          <legend>2 · Images by category</legend>
          <p className="hint">Every image belongs to exactly one category. Nothing is guessed from file names, and logos are never used as event photos.</p>
          {CATEGORIES.map(c => <CategoryBox key={c.id} category={c} />)}
        </fieldset>

        <fieldset className="editor-section">
          <legend>3 · Resource persons</legend>
          <p className="hint">Each person gets a profile card with their own portrait. Leave the list empty if the event had none.</p>
          {persons.map((p, index) => (
            <div className="person-card" key={p.key}>
              <div className="person-photo">
                {p.fileUrl ? <img src={p.fileUrl} alt="" />
                  : p.portrait_asset_id ? <AuthImage src={`/api/assets/${p.portrait_asset_id}/thumb`} token={token} API={API} version={version} />
                  : <div className="img-fallback">No portrait</div>}
                <input type="file" accept="image/png,image/jpeg,image/webp" onChange={e => { choosePortrait(p.key, e.target.files[0]); e.target.value = ""; }} />
              </div>
              <div className="person-fields">
                <label>Full name *<input value={p.name} onChange={e => updatePerson(p.key, { name: e.target.value })} /></label>
                <label>Roll number / ID<input value={p.roll_number} onChange={e => updatePerson(p.key, { roll_number: e.target.value })} /></label>
                <label>Department<input value={p.department} onChange={e => updatePerson(p.key, { department: e.target.value })} /></label>
                <label>Section (e.g. F)<input value={p.section} onChange={e => updatePerson(p.key, { section: e.target.value })} /></label>
                <label className="span2">Designation (for external speakers)<input value={p.designation} onChange={e => updatePerson(p.key, { designation: e.target.value })} /></label>
              </div>
              <button type="button" className="icon-btn danger" title="Remove person" onClick={async () => {
                if (p.id) {
                  if (!window.confirm(`Remove ${p.name} and their portrait?`)) return;
                  try { await api(`/resource-persons/${p.id}`, { method: "DELETE" }); await loadServerState(eventId); } catch (e) { setError(e.message); }
                } else setPersons(rows => rows.filter(r => r.key !== p.key));
              }}><Trash2 size={16} /></button>
            </div>
          ))}
          <button type="button" className="secondary small-btn" onClick={addPerson}><UserPlus size={14} /> Add resource person</button>
          {unassigned.length > 0 && (
            <div className="unassigned">
              <b>Portraits not assigned to anyone (they will not appear in the report)</b>
              {unassigned.map(a => (
                <div className="unassigned-row" key={a.id}>
                  <AuthImage src={a.thumb_url} token={token} API={API} version={version} />
                  <select defaultValue="" onChange={e => assignPortrait(a, e.target.value)}>
                    <option value="">Assign to…</option>
                    {savedPersons.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                  <button type="button" className="icon-btn danger" onClick={() => removeAsset(a)}><Trash2 size={14} /></button>
                </div>
              ))}
            </div>
          )}
        </fieldset>

        <fieldset className="editor-section">
          <legend>4 · Highlights page</legend>
          <label className="wide-field">Tagline under “Event Highlights”
            <input value={form.tagline} onChange={set("tagline")} placeholder="Interaction • Participation • Learning" />
          </label>
          <label className="wide-field">Highlights paragraph
            <textarea rows="4" value={form.highlights} onChange={set("highlights")} placeholder="A short written summary shown under the photographs." />
          </label>
        </fieldset>

        <fieldset className="editor-section">
          <legend>5 · Event snapshots</legend>
          <label className="wide-field">Key highlights — one per line as “Title - description”
            <textarea rows="5" value={form.key_highlights} onChange={set("key_highlights")}
              placeholder={"Spatial Computing - Introduction to AR, VR, MR and XR.\nCareer Opportunities - Insights into future technologies."} />
          </label>
          <label className="wide-field">Event overview<textarea rows="3" value={form.description} onChange={set("description")} /></label>
          <label className="wide-field">Objective<textarea rows="3" value={form.objective} onChange={set("objective")} /></label>
          <label className="wide-field">Activities & interaction<textarea rows="3" value={form.activities} onChange={set("activities")} /></label>
          <label className="wide-field">Outcome<textarea rows="3" value={form.outcomes} onChange={set("outcomes")} /></label>
        </fieldset>

        <fieldset className="editor-section">
          <legend>6 · Extended events (optional extra pages)</legend>
          <p className="hint">Add titled sections (for example one per activity). They are printed on extra “Event Details” pages.</p>
          <ListEditor columns={[{ key: "heading", label: "Section heading" }, { key: "text", label: "Text", textarea: true, width: 3 }]}
            rows={extra} onChange={setExtra} addLabel="Add section" empty={{ heading: "", text: "" }} />
        </fieldset>

        <fieldset className="editor-section">
          <legend>7 · People on the circular & approval page</legend>
          <p className="hint">These come from Club settings. Tick “Customize” only when this event needs different people.</p>
          <OverrideBlock name="leadership" title="Faculty & office bearers (contact table)" columns={LEAD_COLS} empty={{ role: "", name: "", phone: "", designation: "" }} />
          <OverrideBlock name="coordinators" title="Student coordinators" columns={COORD_COLS} empty={{ name: "", roll: "" }} />
          <OverrideBlock name="copy_to" title="Copy to" columns={[{ key: "text", label: "Recipient" }]} empty={{ text: "" }} />
          <OverrideBlock name="signatories" title="Approval signatures" columns={SIG_COLS} empty={{ title: "", name: "", details: "" }} />
        </fieldset>

        {readiness && (
          <div className="readiness">
            <b>{readiness.ready ? <CheckCircle2 size={15} className="good" /> : <AlertTriangle size={15} className="danger" />} Report check · {readiness.pages} page{readiness.pages === 1 ? "" : "s"}</b>
            {readiness.issues.length === 0 && <p className="hint">Everything needed for the standard report is present.</p>}
            <ul>
              {readiness.issues.map((issue, i) => (
                <li key={i} className={issue.level}>{issue.level === "info" ? <Info size={12} /> : <AlertTriangle size={12} />} {issue.message}</li>
              ))}
            </ul>
          </div>
        )}

        <div className="modal-foot">
          <span className="hint">{busy || "Preview builds this event's own PDF so you can check images before approval."}</span>
          <button type="button" className="secondary" onClick={checkReadiness} disabled={!!busy}><CheckCircle2 size={14} /> Check</button>
          <button type="button" className="secondary" onClick={preview} disabled={!!busy}><Eye size={14} /> Save & preview PDF</button>
          <button type="button" className="secondary" onClick={async () => { const id = await saveDraft(); if (id) onSaved("Draft saved."); }} disabled={!!busy}>Save draft</button>
          <button className="primary" disabled={!!busy}>Save & submit</button>
        </div>
      </form>
    </div>
  );
}
