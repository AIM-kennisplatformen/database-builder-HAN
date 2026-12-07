import { useState } from "react";
import type { AnnotationEntityMatch } from "../api/client";
import { EntityPicker } from "./EntityPicker";
import { MetadataFields, TextField } from "./Fields";
import {
  entityLabels,
  getEntityLabel,
  getRelationReference,
  matchesReference,
  relationFields,
  setRelationReference,
  type AnnotationEntity,
  type AnnotationReference,
  type AnnotationRelation,
  type RelationRole,
} from "./model";
import { actionClass, fieldClass } from "./styles";

export function RelationFields({
  groupId,
  relation,
  entities,
  onChange,
}: Readonly<{
  groupId: string;
  relation: AnnotationRelation;
  entities: AnnotationEntity[];
  onChange: (relation: AnnotationRelation) => void;
}>) {
  return (
    <div className="space-y-3">
      {relationFields[relation.kind].roles.map((role) => (
        <ReferenceField
          key={role.name}
          groupId={groupId}
          role={role}
          reference={getRelationReference(relation, role)}
          entities={entities}
          onChange={(reference) => onChange(setRelationReference(relation, role, reference))}
        />
      ))}
      {relation.kind === "employment" && (
        <TextField
          label="Job title"
          value={relation.job_title}
          onChange={(value) => onChange({ ...relation, job_title: value || null })}
        />
      )}
      {"metadata" in relation && (
        <MetadataFields
          entries={relation.metadata}
          onChange={(metadata) => onChange({ ...relation, metadata })}
        />
      )}
    </div>
  );
}

function ReferenceField({
  groupId,
  role,
  reference,
  entities,
  onChange,
}: Readonly<{
  groupId: string;
  role: RelationRole;
  reference?: AnnotationReference;
  entities: AnnotationEntity[];
  onChange: (reference: AnnotationReference) => void;
}>) {
  const [showSearch, setShowSearch] = useState(false);
  const [picked, setPicked] = useState<AnnotationEntityMatch>();
  const options = entities.filter((entity) => role.kinds.includes(entity.kind));
  const selected = reference
    ? options.find((entity) => matchesReference(entity, reference))
    : undefined;
  let label = reference?.id;
  if (selected) label = getEntityLabel(selected) || selected.id;
  else if (picked && reference && matchesReference(picked, reference)) label = picked.label;

  return (
    <fieldset className="min-w-0 space-y-2 rounded-md border border-slate-200 px-2.5 pb-2.5">
      <legend className="px-1 text-sm font-medium">{role.label}</legend>
      {reference?.source === "graph" && (
        <p className="wrap-anywhere text-sm text-slate-700">
          {entityLabels[reference.kind]} · {label}
        </p>
      )}
      {options.length > 0 && (
        <label className="block text-sm">
          <span>In this annotation</span>
          <select
            className={fieldClass}
            value={selected ? getReferenceKey(selected) : ""}
            onChange={(event) => {
              const option = options.find(
                (entity) => getReferenceKey(entity) === event.currentTarget.value,
              );
              if (option) {
                onChange({ id: option.id, kind: option.kind, source: option.source });
                setShowSearch(false);
              }
            }}
          >
            <option value="" disabled>
              Choose an entity
            </option>
            {options.map((option) => (
              <option key={getReferenceKey(option)} value={getReferenceKey(option)}>
                {getEntityLabel(option) || option.id}
              </option>
            ))}
          </select>
        </label>
      )}
      <button
        type="button"
        className={actionClass}
        aria-expanded={showSearch}
        onClick={() => setShowSearch(!showSearch)}
      >
        {showSearch ? "Close search" : "Find existing entity"}
      </button>
      {showSearch && (
        <EntityPicker
          groupId={groupId}
          kinds={role.kinds}
          onPick={(choice) => {
            setPicked(choice);
            onChange({ kind: choice.kind, source: choice.source, id: choice.id });
            setShowSearch(false);
          }}
        />
      )}
    </fieldset>
  );
}

function getReferenceKey(reference: AnnotationReference) {
  return JSON.stringify([reference.source, reference.kind, reference.id]);
}
