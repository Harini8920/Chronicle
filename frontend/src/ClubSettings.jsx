import React, { useState } from "react";
import AuthImage from "./AuthImage.jsx";
import ListEditor from "./ListEditor.jsx";

const parse = (text) => { try { const v = JSON.parse(text || ""); return Array.isArray(v) ? v : []; } catch { return []; } };

const LOGOS = [
  ["university", "University logo"], ["arvr_club", "Club logo"],
  ["csi", "Computer Society of India"], ["iaeng", "IAENG"],
];

/** Central club profile: identity, leadership, coordinators, copy-to, signatories and logos. */
export default function ClubSettings({ profile, setProfile, api, token, API, notify, reload }) {
  const [leadership, setLeadership] = useState(() => parse(profile.leadership));
  const [coordinators, setCoordinators] = useState(() => parse(profile.coordinators));
  const [copyTo, setCopyTo] = useState(() => parse(profile.copy_to).map(text => ({ text })));
  const [signatories, setSignatories] = useState(() => parse(profile.signatories));
  const [logoVersion, setLogoVersion] = useState(0);

  const field = (label, key) => (
    <label>{label}
      <input value={profile[key] || ""} onChange={e => setProfile({ ...profile, [key]: e.target.value })} />
    </label>
  );

  async function save() {
    try {
      const body = {
        institution: profile.institution || "", club_name: profile.club_name || "",
        academic_year: profile.academic_year || "",
        leadership, coordinators, signatories,
        copy_to: copyTo.map(r => r.text).filter(Boolean),
      };
      await api("/profile", { method: "PUT", body: JSON.stringify(body) });
      await reload();
      notify("Club profile saved. New reports use these details.");
    } catch (e) { notify(e.message); }
  }

  async function uploadLogo(slot, file) {
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    try {
      const response = await fetch(`${API}/api/profile/logo/${slot}`, { method: "POST", headers: { Authorization: `Bearer ${token}` }, body });
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Upload failed");
      setLogoVersion(v => v + 1);
      notify("Logo updated.");
    } catch (e) { notify(e.message); }
  }
  async function resetLogo(slot) {
    try {
      await api(`/profile/logo/${slot}`, { method: "DELETE" });
      setLogoVersion(v => v + 1);
      notify("Logo reset to the default.");
    } catch (e) { notify(e.message); }
  }

  return (
    <>
      <div className="settings-card">
        <h3>Club identity</h3>
        <div className="form-grid">
          {field("Institution", "institution")}
          {field("Club name", "club_name")}
          {field("Academic year", "academic_year")}
        </div>
      </div>

      <div className="settings-card">
        <h3>Faculty & office bearers (circular contact table)</h3>
        <ListEditor columns={[{ key: "role", label: "Role" }, { key: "name", label: "Name" }, { key: "phone", label: "Phone" }, { key: "designation", label: "Designation / Dept." }]}
          rows={leadership} onChange={setLeadership} addLabel="Add person" empty={{ role: "", name: "", phone: "", designation: "" }} />
        <p className="hint">Leave a field blank if it is not available — nothing is invented.</p>
      </div>

      <div className="settings-card">
        <h3>Student coordinators</h3>
        <ListEditor columns={[{ key: "name", label: "Name", width: 2 }, { key: "roll", label: "Roll number" }]}
          rows={coordinators} onChange={setCoordinators} addLabel="Add coordinator" empty={{ name: "", roll: "" }} />
      </div>

      <div className="settings-card">
        <h3>Circular “Copy to” list</h3>
        <ListEditor columns={[{ key: "text", label: "Recipient" }]} rows={copyTo} onChange={setCopyTo} addLabel="Add recipient" empty={{ text: "" }} />
      </div>

      <div className="settings-card">
        <h3>Approval signatures (last page of every event)</h3>
        <ListEditor columns={[{ key: "title", label: "Column title" }, { key: "name", label: "Name" }, { key: "details", label: "Roll no. / designation (one per line)", textarea: true, width: 2 }]}
          rows={signatories} onChange={setSignatories} addLabel="Add signatory" empty={{ title: "", name: "", details: "" }} />
        <p className="hint">The first three are printed, left to right (President, Faculty Coordinator, HOD).</p>
        <button className="primary" onClick={save}>Save club profile</button>
      </div>

      <div className="settings-card">
        <h3>Report logos</h3>
        <p className="muted">Shown on the cover and circular only. They are never used as event photographs.</p>
        <div className="logo-grid">
          {LOGOS.map(([slot, label]) => (
            <div className="logo-slot" key={slot}>
              <AuthImage src={`/api/brand/${slot}`} token={token} API={API} version={logoVersion} />
              <b>{label}</b>
              <input type="file" accept="image/png,image/jpeg,image/webp" onChange={e => { uploadLogo(slot, e.target.files[0]); e.target.value = ""; }} />
              <button type="button" className="text-btn" onClick={() => resetLogo(slot)}>Reset to default</button>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
