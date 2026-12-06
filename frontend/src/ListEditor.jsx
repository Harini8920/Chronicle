import React from "react";
import { Plus, Trash2 } from "lucide-react";

/** Small editable table: columns = [{key,label,textarea?,width?}] */
export default function ListEditor({ columns, rows, onChange, addLabel = "Add row", empty = {} }) {
  const update = (index, key, value) =>
    onChange(rows.map((row, i) => (i === index ? { ...row, [key]: value } : row)));
  return (
    <div className="list-editor">
      {rows.map((row, index) => (
        <div className="list-row" key={index}>
          {columns.map(col => (
            <label key={col.key} style={{ flex: col.width || 1 }}>
              {index === 0 && <span>{col.label}</span>}
              {col.textarea ? (
                <textarea rows="2" value={row[col.key] || ""} onChange={e => update(index, col.key, e.target.value)} />
              ) : (
                <input value={row[col.key] || ""} onChange={e => update(index, col.key, e.target.value)} />
              )}
            </label>
          ))}
          <button type="button" className="icon-btn danger" title="Remove" onClick={() => onChange(rows.filter((_, i) => i !== index))}>
            <Trash2 size={15} />
          </button>
        </div>
      ))}
      <button type="button" className="secondary small-btn" onClick={() => onChange([...rows, { ...empty }])}>
        <Plus size={14} /> {addLabel}
      </button>
    </div>
  );
}
