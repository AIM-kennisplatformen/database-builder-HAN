import { useState, type ReactNode } from "react";
import type { AnnotationEntitySearch, AnnotationPayload } from "../api/client";
import { EntityPicker } from "./EntityPicker";
import { EntityFields, MetadataFields } from "./Fields";
import {
  addRelation,
  createEntity,
  entityKinds,
  entityLabels,
  getEntityLabel,
  getEntityRelationRoles,
  getFileDocument,
  getNextLocalId,
  getReferenceKey,
  isRelationOwnedEntity,
  matchesReference,
  referencesEntity,
  relationFields,
  removeRelation,
  type AnnotationEntity,
  type AnnotationReference,
  type EntityKind,
  type RelationKind,
} from "./model";
import { useReferenceLabels } from "./ReferenceLabels";
import { RelationFields } from "./RelationFields";
import { actionClass, fieldClass } from "./styles";

const relationKinds = Object.keys(relationFields) as RelationKind[];

export function AnnotationEntities({
  searchEntities,
  payload,
  file = false,
  documentTemplate = false,
  beforeRelations,
  availableKinds = entityKinds,
  availableRelations = relationKinds,
  onChange,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  payload: AnnotationPayload;
  file?: boolean;
  documentTemplate?: boolean;
  beforeRelations?: ReactNode;
  availableKinds?: readonly EntityKind[];
  availableRelations?: readonly RelationKind[];
  onChange: (payload: AnnotationPayload) => void;
}>) {
  const { labelFor } = useReferenceLabels();
  const { entities, relations } = payload;
  const [kind, setKind] = useState<EntityKind>(availableKinds[0]);
  const [selection, setSelection] = useState<AnnotationReference>();
  const [searchOpen, setSearchOpen] = useState(false);
  const [rowKeys, setRowKeys] = useState(() => relations.map((_, index) => index));
  const [focusedRow, setFocusedRow] = useState<number>();
  const graphOwners = new Map<string, AnnotationReference>(
    relations.flatMap((relation) =>
      relation.kind === "contact_channel" && relation.contactable.kind === "organization"
        ? [[getReferenceKey(relation.contactable), relation.contactable] as const]
        : [],
    ),
  );
  if (selection?.kind === "organization") graphOwners.set(getReferenceKey(selection), selection);
  const selectable = [
    ...entities.filter((entity) => !isRelationOwnedEntity(entity)),
    ...graphOwners.values(),
  ];
  const document = file || documentTemplate ? getFileDocument(entities) : undefined;
  const subject =
    document ??
    selectable.find((entity) => selection && matchesReference(entity, selection)) ??
    selectable[0];
  const subjectEntity =
    document ?? entities.find((entity) => subject && matchesReference(entity, subject));
  const subjectKey = subject && getReferenceKey(subject);
  const lastKey = Math.max(-1, ...rowKeys);
  const keys = relations.map((_, index) => rowKeys[index] ?? lastKey + 1 + index - rowKeys.length);
  const rows = relations.map((relation, index) => ({ relation, index, key: keys[index] }));
  const subjectRows = rows.filter(({ relation }) => subject && referencesEntity(relation, subject));
  const otherRows = rows.filter(({ relation }) =>
    file
      ? document && !referencesEntity(relation, document)
      : !selectable.some((entity) => referencesEntity(relation, entity)),
  );
  const otherFileEntities = file
    ? entities.filter(
        (entity) =>
          !isRelationOwnedEntity(entity) &&
          (!document || !matchesReference(entity, document)) &&
          !relations.some((relation) => referencesEntity(relation, entity)),
      )
    : [];
  const nestedKinds =
    file || documentTemplate
      ? availableKinds.filter((entry) => entry !== "document")
      : availableKinds;

  function selectEntity(entity: AnnotationReference) {
    setSelection(entity);
    setSearchOpen(false);
  }

  function addEntity(nextKind: EntityKind, id: string, source: AnnotationReference["source"]) {
    const entity = createEntity(nextKind, id, source);
    if (!entities.some((entry) => matchesReference(entry, entity))) {
      onChange({ ...payload, entities: [...entities, entity] });
    }
    selectEntity(entity);
  }

  function withDocument() {
    return document && !entities.includes(document)
      ? { ...payload, entities: [...entities, document] }
      : payload;
  }

  function updateEntity(updated: AnnotationEntity) {
    const current = withDocument();
    onChange({
      ...current,
      entities: current.entities.map((entity) =>
        matchesReference(entity, updated) ? updated : entity,
      ),
    });
  }

  function removeEntity(entity: AnnotationEntity) {
    onChange({
      ...payload,
      entities: entities.filter((entry) => !matchesReference(entry, entity)),
    });
  }

  function renderRow(
    { relation, index, key }: (typeof rows)[number],
    anchor?: AnnotationReference,
  ) {
    const label = relationFields[relation.kind].label;
    return (
      <fieldset className="min-w-0 rounded-lg border border-slate-200 bg-white p-3" key={key}>
        <legend className="px-1 text-sm font-semibold">{label}</legend>
        <div className="mb-2 flex justify-end">
          <button
            type="button"
            className={actionClass}
            aria-label={`Remove ${label}`}
            onClick={() => {
              setRowKeys(keys.filter((_, row) => row !== index));
              const updated = removeRelation(payload, index);
              const activeEntities = documentTemplate
                ? updated.entities.filter((entity) =>
                    updated.relations.some((entry) => referencesEntity(entry, entity)),
                  )
                : updated.entities;
              onChange({ ...updated, entities: activeEntities });
            }}
          >
            Remove
          </button>
        </div>
        <RelationFields
          searchEntities={searchEntities}
          relation={relation}
          entities={entities}
          anchor={anchor}
          focusMissingRole={key === focusedRow}
          onRoleFocused={() => setFocusedRow(undefined)}
          availableKinds={nestedKinds}
          allowDocuments={availableKinds.includes("document")}
          onEntityChange={updateEntity}
          onChange={(updated, created) =>
            onChange({
              entities: created ? [...entities, created] : entities,
              relations: relations.map((entry, row) => (row === index ? updated : entry)),
            })
          }
        />
      </fieldset>
    );
  }

  return (
    <div className="space-y-4">
      {!file && !documentTemplate && (
        <section className="space-y-2" aria-label="Select an entity">
          {selectable.length > 0 && (
            <label className="block text-sm font-medium">
              <span>Selected entity</span>
              <select
                className={fieldClass}
                value={subjectKey}
                onChange={(event) => {
                  const entity = selectable.find(
                    (entry) => getReferenceKey(entry) === event.currentTarget.value,
                  );
                  if (entity) selectEntity(entity);
                }}
              >
                {selectable.map((entity) => (
                  <option key={getReferenceKey(entity)} value={getReferenceKey(entity)}>
                    {entityLabels[entity.kind]} ·{" "}
                    {entity.source === "graph" ? labelFor(entity) : getLabel(entity, entities)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <div className="flex flex-wrap items-end gap-2">
            <label className="text-sm font-medium">
              <span>Entity type</span>
              <select
                className={fieldClass}
                value={kind}
                onChange={(event) => {
                  const next = availableKinds.find(
                    (candidate) => candidate === event.currentTarget.value,
                  );
                  if (next) setKind(next);
                }}
              >
                {availableKinds.map((entry) => (
                  <option key={entry} value={entry}>
                    {entityLabels[entry]}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className={actionClass}
              onClick={() => addEntity(kind, getNextLocalId(kind, entities), "local")}
            >
              Add new
            </button>
            <button
              type="button"
              className={actionClass}
              aria-expanded={searchOpen}
              onClick={() => setSearchOpen(!searchOpen)}
            >
              {searchOpen ? "Close search" : "Find existing entity"}
            </button>
          </div>
          {searchOpen && (
            <EntityPicker
              searchEntities={searchEntities}
              kinds={[...availableKinds, "organization"]}
              onPick={(choice) => {
                const picked = availableKinds.find((entry) => entry === choice.kind);
                if (picked) addEntity(picked, choice.id, choice.source);
                else if (choice.kind === "organization") selectEntity(choice);
              }}
            />
          )}
        </section>
      )}
      {!documentTemplate &&
        (subjectEntity ? (
          <EntityDetails
            key={getReferenceKey(subjectEntity)}
            entity={subjectEntity}
            onChange={updateEntity}
            onRemove={
              !file && !relations.some((relation) => referencesEntity(relation, subjectEntity))
                ? () => removeEntity(subjectEntity)
                : undefined
            }
          />
        ) : (
          subject && (
            <p className="text-sm font-medium">
              {entityLabels[subject.kind]} · {labelFor(subject)}
            </p>
          )
        ))}
      {beforeRelations}
      {subject && (
        <section className="space-y-3 border-t border-slate-200 pt-4" aria-label="Relations">
          <h3 className="text-base font-semibold">Relations</h3>
          <AddRelation
            key={subjectKey}
            subject={subject}
            kinds={availableRelations}
            onAdd={(kind, role) => {
              const key = Math.max(-1, ...keys) + 1;
              setRowKeys([...keys, key]);
              setFocusedRow(key);
              onChange(addRelation(withDocument(), kind, { role, entity: subject }));
            }}
          />
          {subjectRows.map((row) => renderRow(row, subject))}
        </section>
      )}
      {(otherRows.length > 0 || otherFileEntities.length > 0) && (
        <section
          aria-label="Other saved annotations"
          className="space-y-3 border-t border-slate-200 pt-4"
        >
          <h3 className="text-base font-semibold">Other saved annotations</h3>
          {otherFileEntities.map((entity) => (
            <EntityDetails
              key={getReferenceKey(entity)}
              entity={entity}
              onChange={updateEntity}
              onRemove={() => removeEntity(entity)}
            />
          ))}
          {otherRows.map((row) => renderRow(row))}
        </section>
      )}
    </div>
  );
}

function getLabel(reference: AnnotationReference, entities: AnnotationEntity[]) {
  const entity = entities.find((entry) => matchesReference(entry, reference));
  return (entity && getEntityLabel(entity)) || reference.id;
}

function EntityDetails({
  entity,
  onChange,
  onRemove,
}: Readonly<{
  entity: AnnotationEntity;
  onChange: (updated: AnnotationEntity) => void;
  onRemove?: () => void;
}>) {
  const { labelFor } = useReferenceLabels();
  return (
    <fieldset className="min-w-0 rounded-lg border border-slate-200 bg-white p-3">
      <legend className="max-w-full wrap-anywhere px-1 text-sm font-semibold">
        {entityLabels[entity.kind]}
      </legend>
      {onRemove && (
        <button type="button" className={actionClass} onClick={onRemove}>
          Remove entity
        </button>
      )}
      {entity.source === "local" ? (
        <div className="grid gap-2 sm:grid-cols-2">
          <EntityFields entity={entity} onChange={onChange} />
        </div>
      ) : (
        <p className="wrap-anywhere text-sm text-slate-700">{labelFor(entity)}</p>
      )}
      {"metadata" in entity && (
        <MetadataFields
          entries={entity.metadata}
          onChange={(metadata) => onChange({ ...entity, metadata })}
        />
      )}
    </fieldset>
  );
}

function AddRelation({
  subject,
  kinds,
  onAdd,
}: Readonly<{
  subject: AnnotationReference;
  kinds: readonly RelationKind[];
  onAdd: (kind: RelationKind, role: (typeof relationFields)[RelationKind]["roles"][number]) => void;
}>) {
  const options = getEntityRelationRoles(subject, kinds);
  const [selected, setSelected] = useState(0);
  const option = options[selected];
  if (!option) return null;
  return (
    <div className="flex flex-wrap items-end gap-2">
      <label className="text-sm font-medium">
        <span>Relation type</span>
        <select
          className={fieldClass}
          value={selected}
          onChange={(event) => setSelected(Number(event.currentTarget.value))}
        >
          {options.map(({ kind, role }, index) => (
            <option key={`${kind}:${role.name}`} value={index}>
              {relationFields[kind].label}
              {options.some((entry) => entry.kind === kind && entry.role !== role)
                ? ` · ${role.label}`
                : ""}
            </option>
          ))}
        </select>
      </label>
      <button type="button" className={actionClass} onClick={() => onAdd(option.kind, option.role)}>
        Add relation
      </button>
    </div>
  );
}
