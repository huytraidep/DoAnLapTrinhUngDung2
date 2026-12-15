"""SQLite vector collection for small RAG catalogs (50 products).

Compatible subset of Chroma collection interface used by app.py. Uses Python's
sqlite3 and exact cosine distance; no external compiled packages required.
"""

import json
import math
import sqlite3
from pathlib import Path


class SQLiteVectorCollection:
    def __init__(self, location: Path):
        self.location = Path(location)
        self.location.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS vectors (
                id TEXT PRIMARY KEY,
                embedding TEXT NOT NULL,
                document TEXT NOT NULL,
                metadata TEXT NOT NULL
            )""")

    def _connect(self):
        return sqlite3.connect(self.location, timeout=20)

    def count(self):
        with self._connect() as con:
            return con.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]

    def get(self, include=None):
        include = include if include is not None else ["documents", "metadatas"]
        with self._connect() as con:
            rows = con.execute("SELECT id, document, metadata FROM vectors ORDER BY id").fetchall()
        result = {"ids": [r[0] for r in rows]}
        if "documents" in include:
            result["documents"] = [r[1] for r in rows]
        if "metadatas" in include:
            result["metadatas"] = [json.loads(r[2]) for r in rows]
        return result

    def add(self, *, ids, embeddings, documents, metadatas):
        if not (len(ids) == len(embeddings) == len(documents) == len(metadatas)):
            raise ValueError("Số vector/văn bản/metadata không trùng khớp.")
        if any(len(v) == 0 for v in embeddings):
            raise ValueError("Vector rỗng.")
        records = [
            (str(i), json.dumps(list(vec)), str(doc), json.dumps(meta, ensure_ascii=False))
            for i, vec, doc, meta in zip(ids, embeddings, documents, metadatas)
        ]
        with self._connect() as con:
            con.executemany(
                "INSERT OR REPLACE INTO vectors (id, embedding, document, metadata) VALUES (?, ?, ?, ?)",
                records,
            )

    def query(self, *, query_embeddings, n_results, include=None):
        with self._connect() as con:
            rows = con.execute("SELECT id, embedding, document, metadata FROM vectors").fetchall()
        documents_out, metadata_out, distances_out, ids_out = [], [], [], []
        for query in query_embeddings:
            q = list(query)
            qnorm = math.sqrt(sum(v * v for v in q))
            matches = []
            for ident, raw_vec, document, raw_metadata in rows:
                v = json.loads(raw_vec)
                if len(v) != len(q):
                    continue
                vnorm = math.sqrt(sum(x * x for x in v))
                similarity = sum(a * b for a, b in zip(q, v)) / (qnorm * vnorm) if qnorm and vnorm else 0
                distance = max(0.0, min(2.0, 1.0 - similarity))
                matches.append((distance, ident, document, json.loads(raw_metadata)))
            matches.sort(key=lambda r: r[0])
            matches = matches[:n_results]
            ids_out.append([r[1] for r in matches])
            documents_out.append([r[2] for r in matches])
            metadata_out.append([r[3] for r in matches])
            distances_out.append([r[0] for r in matches])
        return {"ids": ids_out, "documents": documents_out, "metadatas": metadata_out, "distances": distances_out}
