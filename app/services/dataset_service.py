"""Symptom dataset storage and matching, backed by the database.

The bundled CSV is an import source only: `flask --app run import-symptom-dataset`
loads it once (idempotently, with fingerprint-based deduplication) into the
symptoms / diseases / dataset_records / dataset_record_symptoms tables, and all
matching afterwards happens in SQL.

The output shape of match_symptoms() is identical to the previous CSV-based
implementation, so the AI services and tests keep working unchanged.
"""
import csv
import hashlib
import re
from collections import defaultdict
from pathlib import Path

from sqlalchemy import func, select

from ..extensions import db
from ..models import DatasetRecord, DatasetRecordSymptom, Disease, Symptom

DEFAULT_DATASET_PATH = Path(__file__).resolve().parents[1] / "data" / "datasets" / "medical_symptoms_cleaned.csv"


def normalize_text(text):
    """Normalize symptom names for matching."""
    text = str(text).lower().strip()
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    return " ".join(text.split())


def dataset_is_imported():
    return db.session.scalar(select(func.count()).select_from(Symptom)) > 0


def get_symptom_vocabulary():
    """Valid symptom names from the database."""
    return list(db.session.scalars(select(Symptom.name).order_by(Symptom.name)).all())


def import_symptom_dataset(csv_path=None, chunk_size=2000, progress=None):
    """Import the bundled CSV into the database. Safe to re-run: symptoms and
    diseases are get-or-created, and observations are skipped when a record
    with the identical (disease, symptom-set) fingerprint already exists.
    Returns a stats dict."""
    path = Path(csv_path) if csv_path else DEFAULT_DATASET_PATH
    if not path.exists():
        raise FileNotFoundError(f"Medical dataset not found: {path}")

    with open(path, newline="", encoding="utf-8") as fh:
        header = next(csv.reader(fh), [])
    symptom_names = [c for c in header if c != "diseases"]
    if not symptom_names:
        raise ValueError("Dataset must contain symptom columns next to 'diseases'.")

    # --- symptoms ---------------------------------------------------------
    name_to_id = {s.name: s.id for s in db.session.scalars(select(Symptom)).all()}
    new_symptoms = [Symptom(name=n) for n in symptom_names if n not in name_to_id]
    db.session.add_all(new_symptoms)
    db.session.flush()
    name_to_id.update({s.name: s.id for s in new_symptoms})

    # --- diseases ---------------------------------------------------------
    disease_to_id = {d.name: d.id for d in db.session.scalars(select(Disease)).all()}

    # --- existing observation fingerprints --------------------------------
    seen = set(db.session.scalars(select(DatasetRecord.fingerprint)).all())

    stats = {"symptoms": len(symptom_names), "diseases": 0, "records": 0,
             "edges": 0, "skipped_duplicates": 0}
    record_rows, edge_rows, batch_fps = [], [], set()

    batch_fp_map = {}

    def flush_batch():
        nonlocal record_rows, edge_rows, batch_fps, batch_fp_map
        if not record_rows:
            return
        db.session.execute(DatasetRecord.__table__.insert(), record_rows)
        fps = [r["fingerprint"] for r in record_rows]
        for row_id, fp in db.session.execute(
            select(DatasetRecord.id, DatasetRecord.fingerprint).where(DatasetRecord.fingerprint.in_(fps))
        ).all():
            for sym_id in batch_fp_map[fp]:
                edge_rows.append({"record_id": row_id, "symptom_id": sym_id})
        db.session.execute(DatasetRecordSymptom.__table__.insert(), edge_rows)
        stats["records"] += len(record_rows)
        stats["edges"] += len(edge_rows)
        record_rows, edge_rows, batch_fps, batch_fp_map = [], [], set(), {}
        db.session.commit()
        if progress:
            progress(stats)

    with open(path, newline="", encoding="utf-8") as fh:
        rows = csv.reader(fh)
        columns = next(rows, [])
        disease_col = columns.index("diseases")
        symptom_cols = [(i, name) for i, name in enumerate(columns) if name != "diseases"]
        for values in rows:
            if len(values) != len(columns):
                continue  # malformed row
            row = {"diseases": values[disease_col]}
            row.update((name, values[i]) for i, name in symptom_cols)
            disease = (row.get("diseases") or "").strip()
            if not disease:
                continue
            present = [name_to_id[n] for n in symptom_names
                       if row.get(n) is not None and str(row[n]).strip() == "1"]
            if not present:
                continue
            if disease not in disease_to_id:
                disease_obj = Disease(name=disease)
                db.session.add(disease_obj)
                db.session.flush()
                disease_to_id[disease] = disease_obj.id
                stats["diseases"] += 1
            disease_id = disease_to_id[disease]
            key = ",".join(str(i) for i in sorted(set(present)))
            fingerprint = hashlib.sha1(f"{disease_id}:{key}".encode()).hexdigest()
            if fingerprint in seen or fingerprint in batch_fps:
                stats["skipped_duplicates"] += 1
                continue
            batch_fps.add(fingerprint)
            batch_fp_map[fingerprint] = sorted(set(present))
            record_rows.append({"disease_id": disease_id, "fingerprint": fingerprint})
            if len(record_rows) >= chunk_size:
                flush_batch()

    flush_batch()
    stats["diseases_total"] = len(disease_to_id)
    return stats


def match_symptoms(patient_symptoms, top_n=10):
    """Find diseases with overlapping symptoms in the database.

    This is preliminary matching, not a medical diagnosis. Output shape is
    identical to the previous CSV implementation.
    """
    if not patient_symptoms:
        return {"recognized_symptoms": [], "unrecognized_symptoms": [], "possible_matches": []}

    symptoms = db.session.scalars(select(Symptom)).all()
    by_norm = {normalize_text(s.name): s for s in symptoms}

    recognized, unrecognized, ids = [], [], []
    for name in patient_symptoms:
        sym = by_norm.get(normalize_text(name))
        if sym and sym.name not in recognized:
            recognized.append(sym.name)
            ids.append(sym.id)
        elif not sym and name not in unrecognized:
            unrecognized.append(name)

    if not recognized:
        return {"recognized_symptoms": [], "unrecognized_symptoms": unrecognized, "possible_matches": []}

    id_to_name = {s.id: s.name for s in symptoms}

    totals = dict(db.session.query(DatasetRecord.disease_id, func.count(DatasetRecord.id))
                  .group_by(DatasetRecord.disease_id).all())

    any_counts = dict(db.session.query(DatasetRecord.disease_id, func.count(func.distinct(DatasetRecord.id)))
                      .join(DatasetRecordSymptom, DatasetRecordSymptom.record_id == DatasetRecord.id)
                      .filter(DatasetRecordSymptom.symptom_id.in_(ids))
                      .group_by(DatasetRecord.disease_id).all())

    presence = (db.session.query(DatasetRecord.disease_id, DatasetRecordSymptom.symptom_id)
                .join(DatasetRecordSymptom, DatasetRecordSymptom.record_id == DatasetRecord.id)
                .filter(DatasetRecordSymptom.symptom_id.in_(ids)).distinct().all())

    per_disease = defaultdict(list)
    for disease_id, symptom_id in presence:
        per_disease[disease_id].append(id_to_name[symptom_id])

    n = len(ids)
    sub = (select(DatasetRecordSymptom.record_id)
           .where(DatasetRecordSymptom.symptom_id.in_(ids))
           .group_by(DatasetRecordSymptom.record_id)
           .having(func.count(func.distinct(DatasetRecordSymptom.symptom_id)) == n)
           .subquery())
    all_counts = dict(db.session.query(DatasetRecord.disease_id, func.count(sub.c.record_id))
                      .join(sub, sub.c.record_id == DatasetRecord.id)
                      .group_by(DatasetRecord.disease_id).all())

    disease_names = {d.id: d.name for d in db.session.scalars(select(Disease)).all()}

    results = []
    for disease_id, any_count in any_counts.items():
        found = per_disease.get(disease_id, [])
        results.append({
            "disease": disease_names.get(disease_id, str(disease_id)),
            "matched_symptoms": found,
            "matched_symptom_count": len(found),
            "matching_records": int(all_counts.get(disease_id, 0)),
            "any_symptom_records": int(any_count),
            "total_records": int(totals.get(disease_id, 0)),
        })

    # Rank by how many of the patient's symptoms the disease shares, then by how typical that exact
    # combination is FOR THAT DISEASE (share of its records containing all of them) - not by raw counts,
    # which would always favour diseases that simply have many records.
    # The share is smoothed (+20 pseudo-records) so a disease with 5 of 7 records cannot outrank one
    # with 30 of 69 on small-sample luck; diseases where no record has the full combination come last.
    def share(item, key):
        return item[key] / (item["total_records"] + 20)
    results = sorted(results, key=lambda item: (item["matched_symptom_count"], item["matching_records"] > 0,
                                                share(item, "matching_records"), share(item, "any_symptom_records")),
                     reverse=True)[:top_n]

    return {
        "recognized_symptoms": recognized,
        "unrecognized_symptoms": unrecognized,
        "possible_matches": results,
    }
