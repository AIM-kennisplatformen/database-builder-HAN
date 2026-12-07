import { useState } from "react";
import { EntityPicker } from "./EntityPicker";
import { EntityFields, MetadataFields } from "./Fields";
import {
  createEntity,
  createRelation,
  entityKinds,
  entityLabels,
  getEntityLabel,
  getNextLocalId,
  matchesReference,
  relationFields,
  type AnnotationEntity,
  type AnnotationRelation,
  type EntityKind,
  type RelationKind,
} from "./model";
import { RelationFields } from "./RelationFields";
import { actionClass, fieldClass } from "./styles";

const relationKinds = Object.keys(relationFields) as RelationKind[];

export function EntityList({
  groupId,
  entities,
  onChange,
}: Readonly<{
  groupId: string;
  entities: AnnotationEntity[];
  onChange: (entities: AnnotationEntity[]) => void;
}>) {
  const [kind, setKind] = useState<EntityKind>("person");
  const [showSearch, setShowSearch] = useState(false);
  const [message, setMessage] = useState("");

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
              const next = entityKinds.find((candidate) => candidate === event.currentTarget.value);
              if (next) setKind(next);
            }}
          >
            {entityKinds.map((option) => (
              <option key={option} value={option}>
                {entityLabels[option]}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className={actionClass}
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
          groupId={groupId}
          kinds={entityKinds}
          onPick={(choice) => {
            if (entities.some((entity) => matchesReference(entity, choice))) {
              setMessage("This entity is already in the annotation.");
              return;
            }
            const selectedKind = entityKinds.find((option) => option === choice.kind);
            if (selectedKind)
              onChange([...entities, createEntity(selectedKind, choice.id, choice.source)]);
            setShowSearch(false);
            setMessage("");
          }}
        />
      )}
      {message && <output className="block text-sm text-slate-700">{message}</output>}
      {entities.map((entity) => {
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
            <div className="grid gap-2 sm:grid-cols-2">
              <EntityFields entity={entity} onChange={changeEntity} />
            </div>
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
  groupId,
  entities,
  relations,
  onChange,
}: Readonly<{
  groupId: string;
  entities: AnnotationEntity[];
  relations: AnnotationRelation[];
  onChange: (relations: AnnotationRelation[]) => void;
}>) {
  const [kind, setKind] = useState<RelationKind>("topic_assignment");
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
              const next = relationKinds.find(
                (candidate) => candidate === event.currentTarget.value,
              );
              if (next) setKind(next);
            }}
          >
            {relationKinds.map((option) => (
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
            onChange([...relations, createRelation(kind)]);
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
                  onChange(relations.filter((_, row) => row !== index));
                }}
              >
                Remove
              </button>
            </div>
            <RelationFields
              groupId={groupId}
              relation={relation}
              entities={entities}
              onChange={(updated) =>
                onChange(relations.map((entry, row) => (row === index ? updated : entry)))
              }
            />
          </fieldset>
        );
      })}
    </section>
  );
}
