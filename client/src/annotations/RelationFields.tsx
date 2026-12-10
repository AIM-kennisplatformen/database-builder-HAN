import { useEffect, useId, useRef, useState } from "react";
import type { AnnotationEntitySearch } from "../api/client";
import { EntityPicker } from "./EntityPicker";
import { EntityFields, MetadataFields, TextField } from "./Fields";
import {
  entityLabels,
  createEntity,
  getEntityLabel,
  getNextLocalId,
  getReferenceKey,
  getRelationReference,
  matchesReference,
  relationFields,
  setRelationReference,
  type AnnotationEntity,
  type AnnotationReference,
  type AnnotationRelation,
  type EntityKind,
  type RelationRole,
} from "./model";
import { useReferenceLabels } from "./ReferenceLabels";
import { actionClass, fieldClass } from "./styles";

export function RelationFields({
  searchEntities,
  relation,
  entities,
  onChange,
  onEntityChange,
  allowDocuments,
  anchor,
  availableKinds,
  focusMissingRole,
  onRoleFocused,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  relation: AnnotationRelation;
  entities: AnnotationEntity[];
  onChange: (relation: AnnotationRelation, created?: AnnotationEntity) => void;
  onEntityChange: (entity: AnnotationEntity) => void;
  allowDocuments: boolean;
  anchor?: AnnotationReference;
  focusMissingRole: boolean;
  onRoleFocused: () => void;
  availableKinds: readonly EntityKind[];
}>) {
  const { labelFor } = useReferenceLabels();
  const { roles } = relationFields[relation.kind];
  const anchorRole = roles.find((role) => {
    const reference = getRelationReference(relation, role);
    return reference && anchor && matchesReference(reference, anchor);
  });
  const ownerSelected = roles.every(
    (role) => role.ownsEntity || getRelationReference(relation, role)?.id,
  );
  const editableRoles = roles.filter((role) => !role.ownsEntity && role !== anchorRole);
  const firstMissing = editableRoles.find((role) =>
    isMissingReference(getRelationReference(relation, role), entities),
  );
  return (
    <div className="space-y-3">
      {editableRoles.map((role) => (
        <ReferenceField
          key={role.name}
          focus={focusMissingRole && role === firstMissing}
          onFocused={onRoleFocused}
          searchEntities={searchEntities}
          role={
            allowDocuments
              ? role
              : { ...role, kinds: role.kinds.filter((kind) => kind !== "document") }
          }
          reference={getRelationReference(relation, role)}
          entities={entities}
          availableKinds={availableKinds}
          onEntityChange={onEntityChange}
          onChange={(reference, created) =>
            onChange(setRelationReference(relation, role, reference), created)
          }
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
                  <p className="wrap-anywhere text-sm text-slate-700">
                    {reference?.id ? labelFor(reference) : `Choose ${role.label.toLowerCase()}.`}
                  </p>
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

function isMissingReference(
  reference: AnnotationReference | undefined,
  entities: AnnotationEntity[],
) {
  return (
    !reference?.id ||
    (reference.source === "local" &&
      !entities.some((entity) => matchesReference(entity, reference)))
  );
}

function ReferenceField({
  searchEntities,
  focus,
  onFocused,
  role,
  reference,
  entities,
  availableKinds,
  onEntityChange,
  onChange,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  role: RelationRole;
  focus: boolean;
  onFocused: () => void;
  reference?: AnnotationReference;
  entities: AnnotationEntity[];
  availableKinds: readonly EntityKind[];
  onEntityChange: (entity: AnnotationEntity) => void;
  onChange: (reference: AnnotationReference, created?: AnnotationEntity) => void;
}>) {
  const [showSearch, setShowSearch] = useState(false);
  const { labelFor } = useReferenceLabels();
  const field = useRef<HTMLFieldSetElement>(null);
  const messageId = useId();
  const missing = isMissingReference(reference, entities);
  useEffect(() => {
    if (!focus) return;
    field.current?.querySelector<HTMLElement>("select, button")?.focus();
    onFocused();
  }, [focus, onFocused]);
  const options = entities.filter((entity) => role.kinds.includes(entity.kind));
  const selected = reference
    ? options.find((entity) => matchesReference(entity, reference))
    : undefined;
  const creatable = availableKinds.filter((kind) => role.kinds.includes(kind));

  return (
    <fieldset
      ref={field}
      aria-describedby={missing ? messageId : undefined}
      className="min-w-0 space-y-2 rounded-md border border-slate-200 px-2.5 pb-2.5"
    >
      <legend className="px-1 text-sm font-medium">{role.label}</legend>
      {missing && (
        <p id={messageId} className="text-sm text-red-800">
          Choose an entity for this role.
        </p>
      )}
      {reference?.source === "graph" && reference.id && (
        <p className="wrap-anywhere text-sm text-slate-700">{labelFor(reference)}</p>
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
                {option.source === "graph" ? labelFor(option) : getEntityLabel(option) || option.id}
              </option>
            ))}
          </select>
        </label>
      )}
      {role.kinds.length > 0 && (
        <button
          type="button"
          className={actionClass}
          aria-expanded={showSearch}
          onClick={() => setShowSearch(!showSearch)}
        >
          {showSearch ? "Close search" : "Find existing entity"}
        </button>
      )}
      {creatable.map((kind) => (
        <button
          key={kind}
          type="button"
          className={actionClass}
          onClick={() => {
            const entity = createEntity(kind, getNextLocalId(kind, entities), "local");
            onChange(entity, entity);
            setShowSearch(false);
          }}
        >
          Create {entityLabels[kind].toLowerCase()}
        </button>
      ))}
      {showSearch && (
        <EntityPicker
          searchEntities={searchEntities}
          kinds={role.kinds}
          onPick={(choice) => {
            onChange({ kind: choice.kind, source: choice.source, id: choice.id });
            setShowSearch(false);
          }}
        />
      )}
      {selected?.source === "local" && (
        <div key={getReferenceKey(selected)}>
          <div className="grid gap-2 sm:grid-cols-2">
            <EntityFields entity={selected} onChange={onEntityChange} />
          </div>
          {"metadata" in selected && (
            <MetadataFields
              entries={selected.metadata}
              onChange={(metadata) => onEntityChange({ ...selected, metadata })}
            />
          )}
        </div>
      )}
    </fieldset>
  );
}
