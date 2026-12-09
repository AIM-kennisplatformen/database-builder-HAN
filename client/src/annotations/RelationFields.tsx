import { useState } from "react";
import type { AnnotationEntityMatch, AnnotationEntitySearch } from "../api/client";
import { EntityPicker } from "./EntityPicker";
import { EntityFields, MetadataFields, TextField } from "./Fields";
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
  searchEntities,
  relation,
  entities,
  onChange,
  onEntityChange,
  allowDocuments,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  relation: AnnotationRelation;
  entities: AnnotationEntity[];
  onChange: (relation: AnnotationRelation) => void;
  onEntityChange: (entity: AnnotationEntity) => void;
  allowDocuments: boolean;
}>) {
  const { roles } = relationFields[relation.kind];
  const ownerSelected = roles.every(
    (role) => role.ownsEntity || getRelationReference(relation, role)?.id,
  );
  return (
    <div className="space-y-3">
      {roles
        .filter((role) => !role.ownsEntity)
        .map((role) => (
          <ReferenceField
            key={role.name}
            searchEntities={searchEntities}
            role={
              allowDocuments
                ? role
                : { ...role, kinds: role.kinds.filter((kind) => kind !== "document") }
            }
            reference={getRelationReference(relation, role)}
            entities={entities}
            onChange={(reference) => onChange(setRelationReference(relation, role, reference))}
          />
        ))}
      {ownerSelected &&
        roles
          .filter((role) => role.ownsEntity)
          .map((role) => {
            const reference = getRelationReference(relation, role);
            const entity =
              reference && entities.find((entry) => matchesReference(entry, reference));
            return (
              <fieldset
                key={role.name}
                className="grid min-w-0 gap-2 rounded-md border border-slate-200 px-2.5 pb-2.5 sm:grid-cols-2"
              >
                <legend className="px-1 text-sm font-medium">{role.label}</legend>
                {entity?.source === "local" ? (
                  <EntityFields entity={entity} onChange={onEntityChange} />
                ) : (
                  <p className="wrap-anywhere text-sm text-slate-700">{reference?.id}</p>
                )}
              </fieldset>
            );
          })}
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
  searchEntities,
  role,
  reference,
  entities,
  onChange,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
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
          searchEntities={searchEntities}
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
