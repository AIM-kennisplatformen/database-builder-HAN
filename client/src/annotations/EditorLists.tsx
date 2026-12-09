import { useState } from "react";
import type { AnnotationEntitySearch, AnnotationPayload } from "../api/client";
import { EntityPicker } from "./EntityPicker";
import { EntityFields, MetadataFields } from "./Fields";
import {
  addRelation,
  createEntity,
  entityKinds,
  entityLabels,
  getEntityLabel,
  getNextLocalId,
  isRelationOwnedEntity,
  matchesReference,
  relationFields,
  removeRelation,
  type AnnotationEntity,
  type EntityKind,
  type RelationKind,
} from "./model";
import { RelationFields } from "./RelationFields";
import { actionClass, fieldClass } from "./styles";

const relationKinds = Object.keys(relationFields) as RelationKind[];

export function EntityList({
  searchEntities,
  entities,
  singleLocalDocument = false,
  availableKinds = entityKinds,
  onChange,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  entities: AnnotationEntity[];
  singleLocalDocument?: boolean;
  availableKinds?: readonly EntityKind[];
  onChange: (entities: AnnotationEntity[]) => void;
}>) {
  const [kind, setKind] = useState<EntityKind>(availableKinds[0]);
  const [showSearch, setShowSearch] = useState(false);
  const [message, setMessage] = useState("");
  const documentAlreadyAdded =
    singleLocalDocument &&
    entities.some((entity) => entity.kind === "document" && entity.source === "local");

  return (
    <section className="space-y-3" aria-label="Entities">
      <h3 className="text-base font-semibold">Entities</h3>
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
            {availableKinds.map((option) => (
              <option key={option} value={option}>
                {entityLabels[option]}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className={actionClass}
          disabled={kind === "document" && documentAlreadyAdded}
          onClick={() => {
            onChange([...entities, createEntity(kind, getNextLocalId(kind, entities), "local")]);
            setMessage("");
          }}
        >
          Add new
        </button>
        <button
          type="button"
          className={actionClass}
          aria-expanded={showSearch}
          onClick={() => setShowSearch(!showSearch)}
        >
          {showSearch ? "Close search" : "Add existing"}
        </button>
      </div>
      {showSearch && (
        <EntityPicker
          searchEntities={searchEntities}
          kinds={availableKinds}
          onPick={(choice) => {
            if (entities.some((entity) => matchesReference(entity, choice))) {
              setMessage("This entity is already in the annotation.");
              return;
            }
            const selectedKind = availableKinds.find((option) => option === choice.kind);
            if (selectedKind)
              onChange([...entities, createEntity(selectedKind, choice.id, choice.source)]);
            setShowSearch(false);
            setMessage("");
          }}
        />
      )}
      {message && <output className="block text-sm text-slate-700">{message}</output>}
      {kind === "document" && documentAlreadyAdded && (
        <p className="text-sm text-slate-700">
          A new Document represents the file you are editing. Use Add existing for other documents.
        </p>
      )}
      {entities
        .filter((entity) => !isRelationOwnedEntity(entity))
        .map((entity) => {
          const label = getEntityLabel(entity) || entity.id;
          function changeEntity(updated: AnnotationEntity) {
            onChange(entities.map((entry) => (matchesReference(entry, entity) ? updated : entry)));
          }
          return (
            <fieldset
              className="min-w-0 rounded-lg border border-slate-200 bg-white p-3"
              key={JSON.stringify([entity.source, entity.kind, entity.id])}
            >
              <legend className="max-w-full wrap-anywhere px-1 text-sm font-semibold">
                {entityLabels[entity.kind]} · {label}
              </legend>
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="min-w-0 wrap-anywhere text-xs text-slate-600">
                  {entity.source === "graph" ? `Existing · ${entity.id}` : "New entity"}
                </span>
                <button
                  type="button"
                  className={actionClass}
                  aria-label={`Remove ${label}`}
                  onClick={() =>
                    onChange(entities.filter((entry) => !matchesReference(entry, entity)))
                  }
                >
                  Remove
                </button>
              </div>
              {entity.source === "local" && (
                <div className="grid gap-2 sm:grid-cols-2">
                  <EntityFields entity={entity} onChange={changeEntity} />
                </div>
              )}
              {"metadata" in entity && (
                <MetadataFields
                  entries={entity.metadata}
                  onChange={(metadata) => changeEntity({ ...entity, metadata })}
                />
              )}
            </fieldset>
          );
        })}
    </section>
  );
}

export function RelationList({
  searchEntities,
  payload,
  availableRelations = relationKinds,
  allowDocuments = true,
  onChange,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  payload: AnnotationPayload;
  availableRelations?: readonly RelationKind[];
  allowDocuments?: boolean;
  onChange: (payload: AnnotationPayload) => void;
}>) {
  const { entities, relations } = payload;
  const [kind, setKind] = useState<RelationKind>(
    availableRelations.includes("topic_assignment") ? "topic_assignment" : availableRelations[0],
  );
  const [rowKeys, setRowKeys] = useState(() => relations.map((_, index) => index));

  return (
    <section aria-label="Relations" className="space-y-3 border-t border-slate-200 pt-4">
      <h3 className="text-base font-semibold">Relations</h3>
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm font-medium">
          <span>Relation type</span>
          <select
            className={fieldClass}
            value={kind}
            onChange={(event) => {
              const next = availableRelations.find(
                (candidate) => candidate === event.currentTarget.value,
              );
              if (next) setKind(next);
            }}
          >
            {availableRelations.map((option) => (
              <option key={option} value={option}>
                {relationFields[option].label}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className={actionClass}
          onClick={() => {
            setRowKeys([...rowKeys, Math.max(-1, ...rowKeys) + 1]);
            onChange(addRelation(payload, kind));
          }}
        >
          Add relation
        </button>
      </div>
      {relations.map((relation, index) => {
        const label = relationFields[relation.kind].label;
        return (
          <fieldset
            className="min-w-0 rounded-lg border border-slate-200 bg-white p-3"
            key={rowKeys[index]}
          >
            <legend className="px-1 text-sm font-semibold">{label}</legend>
            <div className="mb-2 flex justify-end">
              <button
                type="button"
                className={actionClass}
                aria-label={`Remove ${label}`}
                onClick={() => {
                  setRowKeys(rowKeys.filter((_, row) => row !== index));
                  onChange(removeRelation(payload, index));
                }}
              >
                Remove
              </button>
            </div>
            <RelationFields
              searchEntities={searchEntities}
              relation={relation}
              entities={entities}
              allowDocuments={allowDocuments}
              onChange={(updated) =>
                onChange({
                  ...payload,
                  relations: relations.map((entry, row) => (row === index ? updated : entry)),
                })
              }
              onEntityChange={(updated) =>
                onChange({
                  ...payload,
                  entities: entities.map((entity) =>
                    matchesReference(entity, updated) ? updated : entity,
                  ),
                })
              }
            />
          </fieldset>
        );
      })}
    </section>
  );
}
