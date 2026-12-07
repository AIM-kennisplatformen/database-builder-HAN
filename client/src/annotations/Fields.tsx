import { useState } from "react";
import type { AnnotationEntity } from "./model";
import { actionClass, fieldClass } from "./styles";

type MetadataEntry = Extract<AnnotationEntity, { metadata: unknown }>["metadata"][number];

export function TextField({
  label,
  value,
  onChange,
}: Readonly<{
  label: string;
  value?: string | null;
  onChange: (value: string) => void;
}>) {
  return (
    <label className="block min-w-0 text-sm font-medium">
      {label}
      <input
        className={fieldClass}
        value={value ?? ""}
        onChange={(event) => onChange(event.currentTarget.value)}
      />
    </label>
  );
}

export function EntityFields({
  entity,
  onChange,
}: Readonly<{
  entity: AnnotationEntity;
  onChange: (entity: AnnotationEntity) => void;
}>) {
  switch (entity.kind) {
    case "person":
      return (
        <>
          <TextField
            label="Given name"
            value={entity.given_name}
            onChange={(value) => onChange({ ...entity, given_name: value || null })}
          />
          <TextField
            label="Surname"
            value={entity.surname}
            onChange={(value) => onChange({ ...entity, surname: value || null })}
          />
        </>
      );
    case "contact_card":
      return (
        <>
          <TextField
            label="Email"
            value={entity.mail}
            onChange={(value) => onChange({ ...entity, mail: value || null })}
          />
          <TextField
            label="Phone"
            value={entity.phone}
            onChange={(value) => onChange({ ...entity, phone: value || null })}
          />
          <TextField
            label="Website"
            value={entity.website}
            onChange={(value) => onChange({ ...entity, website: value || null })}
          />
        </>
      );
    case "project":
      return (
        <>
          <TextField
            label="Project name"
            value={entity.project_name}
            onChange={(value) => onChange({ ...entity, project_name: value || null })}
          />
          <TextField
            label="Manual project ID"
            value={entity.project_id_manual}
            onChange={(value) => onChange({ ...entity, project_id_manual: value || null })}
          />
        </>
      );
    case "document":
      return (
        <TextField
          label="Title"
          value={entity.title}
          onChange={(value) => onChange({ ...entity, title: value || null })}
        />
      );
    case "topic":
      return (
        <TextField
          label="Topic name"
          value={entity.topic_name}
          onChange={(value) => onChange({ ...entity, topic_name: value || null })}
        />
      );
  }
}

export function MetadataFields({
  entries,
  onChange,
}: Readonly<{
  entries: MetadataEntry[];
  onChange: (entries: MetadataEntry[]) => void;
}>) {
  const [rowKeys, setRowKeys] = useState(() => entries.map((_, index) => index));
  function updateEntry(index: number, patch: Partial<MetadataEntry>) {
    onChange(entries.map((entry, row) => (row === index ? { ...entry, ...patch } : entry)));
  }

  return (
    <div className="mt-3 space-y-2 border-t border-slate-200 pt-3">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-sm font-semibold">Metadata</h4>
        <button
          type="button"
          className={actionClass}
          onClick={() => {
            setRowKeys([...rowKeys, Math.max(-1, ...rowKeys) + 1]);
            onChange([...entries, { key: "", value: "" }]);
          }}
        >
          Add metadata
        </button>
      </div>
      {entries.map((entry, index) => (
        <div className="grid items-end gap-2 sm:grid-cols-[1fr_1fr_auto]" key={rowKeys[index]}>
          <TextField
            label="Key"
            value={entry.key}
            onChange={(key) => updateEntry(index, { key })}
          />
          <TextField
            label="Value"
            value={entry.value}
            onChange={(value) => updateEntry(index, { value })}
          />
          <button
            type="button"
            className={actionClass}
            aria-label={`Remove metadata ${entry.key || index + 1}`}
            onClick={() => {
              setRowKeys(rowKeys.filter((_, row) => row !== index));
              onChange(entries.filter((_, row) => row !== index));
            }}
          >
            Remove
          </button>
        </div>
      ))}
    </div>
  );
}
