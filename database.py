# -*- coding: utf-8 -*-
"""
COUCHE BASE DE DONNÉES HYBRIDE (SQLite local / PostgreSQL Cloud) — UNASMOH CAP-HAÏTIEN
Utilise SQLite (`unasmoh.db`) en local par défaut, ou PostgreSQL (Neon / Supabase / Render)
automatiquement lorsque la variable d'environnement `DATABASE_URL` est définie.
"""

from decimal import Decimal
import os
import re
import sqlite3
from datetime import date, timedelta

LOCAL_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unasmoh.db")
DB_PATH = os.environ.get("DATABASE_URL") or LOCAL_DB_PATH


def is_postgres_url(db_target: str) -> bool:
    """Indique si la cible base de données est une URL PostgreSQL."""
    if not isinstance(db_target, str):
        return False
    lower = db_target.strip().lower()
    return lower.startswith("postgres://") or lower.startswith("postgresql://")


def _normalize_pg_dsn(dsn: str) -> str:
    if dsn.startswith("postgres://"):
        return "postgresql://" + dsn[len("postgres://"):]
    return dsn


def _adapt_sql_for_postgres(sql: str) -> str:
    """Convertit les requêtes SQLite en syntaxe PostgreSQL compatible."""
    adapted = sql.strip()
    adapted = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "SERIAL PRIMARY KEY",
        adapted,
        flags=re.IGNORECASE,
    )
    adapted = re.sub(r"\bREAL\b", "NUMERIC(10, 2)", adapted, flags=re.IGNORECASE)
    adapted = adapted.replace("?", "%s")
    return adapted


class HybridRow(dict):
    """Ligne compatible à la fois par nom de colonne (row['nom']), index (row[0]) et dict(row)."""

    def __init__(self, columns, values):
        converted = [float(v) if isinstance(v, Decimal) else v for v in values]
        super().__init__(zip(columns, converted))
        self._values = converted

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class PostgresCursorWrapper:
    """Adapte un curseur psycopg2 à l'interface sqlite3.Cursor utilisée par l'application."""

    def __init__(self, pg_cursor):
        self._cursor = pg_cursor
        self.lastrowid = None

    def _wrap_row(self, row):
        if row is None:
            return None
        cols = [desc[0] for desc in self._cursor.description]
        return HybridRow(cols, row)

    def execute(self, sql: str, params=()):
        adapted = _adapt_sql_for_postgres(sql)
        is_insert = adapted.lstrip().upper().startswith("INSERT")
        append_returning = is_insert and "RETURNING" not in adapted.upper()
        if append_returning:
            adapted = adapted.rstrip(";") + " RETURNING id"

        self._cursor.execute(adapted, params or ())
        if append_returning and self._cursor.description:
            row = self._cursor.fetchone()
            self.lastrowid = row[0] if row else None
        else:
            self.lastrowid = None
        return self

    def executemany(self, sql: str, seq_of_params):
        adapted = _adapt_sql_for_postgres(sql)
        self._cursor.executemany(adapted, seq_of_params)
        self.lastrowid = None
        return self

    def fetchone(self):
        return self._wrap_row(self._cursor.fetchone())

    def fetchall(self):
        if not self._cursor.description:
            return []
        cols = [desc[0] for desc in self._cursor.description]
        return [HybridRow(cols, r) for r in self._cursor.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class PostgresConnectionWrapper:
    """Adapte une connexion psycopg2 à l'interface sqlite3.Connection."""

    is_postgres = True

    def __init__(self, dsn: str):
        import psycopg2

        self._conn = psycopg2.connect(_normalize_pg_dsn(dsn))

    def cursor(self):
        return PostgresCursorWrapper(self._conn.cursor())

    def execute(self, sql: str, params=()):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def get_connection(db_path: str = DB_PATH):
    """Retourne une connexion SQLite ou PostgreSQL selon la configuration."""
    target = db_path or DB_PATH
    if is_postgres_url(target):
        return PostgresConnectionWrapper(target)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _sync_postgres_sequences(conn):
    """Synchronise les séquences SERIAL PostgreSQL après insertion d'IDs explicites."""
    if not getattr(conn, "is_postgres", False):
        return
    tables = (
        "campus", "programmes", "filieres", "horaires", "loisirs",
        "utilisateurs", "etudiants", "inscriptions", "pieces_dossier",
        "paiements", "enseignants", "cours", "seances",
        "inscriptions_cours", "evaluations", "notes", "journal_notes", "resultats",
    )
    cur = conn.cursor()
    for table in tables:
        cur.execute(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 1), true)"
        )
    conn.commit()


def init_db(db_path: str = DB_PATH, seed_demo: bool = False):
    """Initialise toutes les tables SQLite/PostgreSQL et injecte les référentiels par défaut si vide."""
    conn = get_connection(db_path)
    is_pg = getattr(conn, "is_postgres", False)
    cur = conn.cursor()
    if is_pg:
        cur.execute("SELECT pg_advisory_lock(842026)")

    try:
        _init_schema_and_seed(conn, cur, seed_demo)
    finally:
        if is_pg:
            try:
                cur.execute("SELECT pg_advisory_unlock(842026)")
                conn.commit()
            except Exception:
                pass
        conn.close()


def _init_schema_and_seed(conn, cur, seed_demo: bool):
    """Crée les tables et peuple les référentiels sous verrou."""

    # 1. Paramètres globaux configurables (RF8, Section 5.2, 5.3, RG5)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS parametres (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        devise TEXT NOT NULL DEFAULT '$',
        frais_inscription REAL NOT NULL DEFAULT 300.0,
        frais_entree REAL NOT NULL DEFAULT 2500.0,
        frais_semestriel_demi_bourse REAL NOT NULL DEFAULT 3500.0,
        frais_semestriel_sans_bourse REAL NOT NULL DEFAULT 7000.0,
        frais_annuel_bourse_partielle REAL NOT NULL DEFAULT 5000.0,
        date_rentree TEXT NOT NULL DEFAULT 'Novembre 2026',
        bareme_notes REAL NOT NULL DEFAULT 100.0,
        seuil_reussite REAL NOT NULL DEFAULT 60.0
    )
    """)

    # 2. Campus (Section 1 & RF8)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS campus (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom TEXT UNIQUE NOT NULL,
        adresse TEXT NOT NULL,
        telephone TEXT DEFAULT '',
        est_siege INTEGER NOT NULL DEFAULT 0
    )
    """)

    # 3. Programmes (Demi-bourse, Sans demi-bourse, Bourse partielle)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS programmes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        libelle TEXT NOT NULL,
        duree_ans TEXT NOT NULL,
        description TEXT NOT NULL
    )
    """)

    # 4. Filières (Section 5.1)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS filieres (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom TEXT UNIQUE NOT NULL,
        programme_type TEXT NOT NULL,
        faculte TEXT NOT NULL,
        duree TEXT NOT NULL
    )
    """)

    # 5. Horaires & Loisirs (Tables de référence Section 8)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS horaires (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        libelle TEXT UNIQUE NOT NULL,
        plage TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS loisirs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        libelle TEXT UNIQUE NOT NULL
    )
    """)

    # 6. Utilisateurs (Section 4 : Acteurs)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS utilisateurs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        identifiant TEXT UNIQUE NOT NULL,
        mot_de_passe TEXT NOT NULL,
        nom_complet TEXT NOT NULL,
        role TEXT NOT NULL
    )
    """)

    # 7. Étudiants (RG1 : Unicité nom + prénom + date_naissance)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS etudiants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        matricule TEXT UNIQUE NOT NULL,
        nom TEXT NOT NULL,
        prenom TEXT NOT NULL,
        date_naissance TEXT NOT NULL,
        sexe TEXT NOT NULL,
        email TEXT NOT NULL,
        telephone TEXT NOT NULL,
        loisirs TEXT DEFAULT ''
    )
    """)
    cur.execute("""
    CREATE UNIQUE INDEX IF NOT EXISTS idx_etudiant_unique_rg1
    ON etudiants(LOWER(TRIM(nom)), LOWER(TRIM(prenom)), date_naissance)
    """)

    # 8. Inscriptions
    cur.execute("""
    CREATE TABLE IF NOT EXISTS inscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        etudiant_id INTEGER NOT NULL,
        campus_id INTEGER NOT NULL,
        filiere_id INTEGER NOT NULL,
        type_programme TEXT NOT NULL,
        horaire TEXT NOT NULL,
        annee_academique TEXT NOT NULL DEFAULT '2026-2027',
        date_inscription TEXT NOT NULL,
        statut_dossier TEXT NOT NULL DEFAULT 'Incomplet',
        frais_totaux_dus REAL NOT NULL,
        FOREIGN KEY (etudiant_id) REFERENCES etudiants(id) ON DELETE CASCADE,
        FOREIGN KEY (campus_id) REFERENCES campus(id),
        FOREIGN KEY (filiere_id) REFERENCES filieres(id)
    )
    """)

    # 9. Pièces du dossier d'admission (6 pièces - Section 5.4, RG2)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS pieces_dossier (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inscription_id INTEGER UNIQUE NOT NULL,
        photo_id INTEGER NOT NULL DEFAULT 0,
        acte_naissance INTEGER NOT NULL DEFAULT 0,
        certificat_bacc INTEGER NOT NULL DEFAULT 0,
        frais_inscription_paye INTEGER NOT NULL DEFAULT 0,
        carte_cin_nif INTEGER NOT NULL DEFAULT 0,
        fiche_admission INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (inscription_id) REFERENCES inscriptions(id) ON DELETE CASCADE
    )
    """)

    # 10. Paiements (RF5, RG4)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS paiements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inscription_id INTEGER NOT NULL,
        date_paiement TEXT NOT NULL,
        montant REAL NOT NULL,
        objet TEXT NOT NULL,
        numero_recu TEXT UNIQUE NOT NULL,
        agent TEXT NOT NULL DEFAULT 'Agent',
        FOREIGN KEY (inscription_id) REFERENCES inscriptions(id) ON DELETE CASCADE
    )
    """)

    # 11. Enseignants (RF10)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS enseignants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom TEXT NOT NULL,
        contact TEXT NOT NULL,
        email TEXT DEFAULT '',
        specialite TEXT NOT NULL
    )
    """)

    # 12. Cours (RF9)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS cours (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        intitule TEXT NOT NULL,
        credits INTEGER NOT NULL DEFAULT 3,
        volume_horaire INTEGER NOT NULL DEFAULT 45,
        semestre TEXT NOT NULL DEFAULT 'Semestre 1',
        filiere_id INTEGER NOT NULL,
        enseignant_id INTEGER,
        FOREIGN KEY (filiere_id) REFERENCES filieres(id) ON DELETE CASCADE,
        FOREIGN KEY (enseignant_id) REFERENCES enseignants(id) ON DELETE SET NULL
    )
    """)

    # 13. Séances / Emploi du temps (RF11, RG8)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS seances (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cours_id INTEGER NOT NULL,
        jour TEXT NOT NULL,
        heure_debut TEXT NOT NULL,
        heure_fin TEXT NOT NULL,
        salle TEXT NOT NULL,
        campus_id INTEGER NOT NULL,
        horaire TEXT NOT NULL,
        FOREIGN KEY (cours_id) REFERENCES cours(id) ON DELETE CASCADE,
        FOREIGN KEY (campus_id) REFERENCES campus(id)
    )
    """)

    # 14. Inscriptions aux cours & Résultats (RF12, RF15, RG3, RG6, RG7)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS inscriptions_cours (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inscription_id INTEGER NOT NULL,
        cours_id INTEGER NOT NULL,
        semestre TEXT NOT NULL,
        moyenne_cours REAL,
        resultat TEXT NOT NULL DEFAULT 'En attente',
        credits_acquis INTEGER NOT NULL DEFAULT 0,
        UNIQUE(inscription_id, cours_id),
        FOREIGN KEY (inscription_id) REFERENCES inscriptions(id) ON DELETE CASCADE,
        FOREIGN KEY (cours_id) REFERENCES cours(id) ON DELETE CASCADE
    )
    """)

    # 15. Évaluations (RF13)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS evaluations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cours_id INTEGER NOT NULL,
        type_eval TEXT NOT NULL,
        ponderation REAL NOT NULL,
        date_eval TEXT NOT NULL,
        session TEXT NOT NULL DEFAULT 'Normale',
        FOREIGN KEY (cours_id) REFERENCES cours(id) ON DELETE CASCADE
    )
    """)

    # 16. Notes (RF14, RG5, RG9)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inscription_id INTEGER NOT NULL,
        evaluation_id INTEGER NOT NULL,
        valeur REAL NOT NULL,
        validee INTEGER NOT NULL DEFAULT 0,
        UNIQUE(inscription_id, evaluation_id),
        FOREIGN KEY (inscription_id) REFERENCES inscriptions(id) ON DELETE CASCADE,
        FOREIGN KEY (evaluation_id) REFERENCES evaluations(id) ON DELETE CASCADE
    )
    """)

    # 17. Journal de modification des notes validées (RG9 / RF14)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS journal_notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        note_id INTEGER NOT NULL,
        auteur TEXT NOT NULL,
        date_modif TEXT NOT NULL,
        ancienne_valeur REAL NOT NULL,
        nouvelle_valeur REAL NOT NULL,
        motif TEXT DEFAULT '',
        FOREIGN KEY (note_id) REFERENCES notes(id) ON DELETE CASCADE
    )
    """)

    # 18. Résultats semestriels consolidés (Section 8 : resultat)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS resultats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inscription_id INTEGER NOT NULL,
        semestre TEXT NOT NULL,
        moyenne_semestrielle REAL,
        credits_totaux INTEGER NOT NULL DEFAULT 0,
        decision TEXT NOT NULL DEFAULT 'En attente',
        UNIQUE(inscription_id, semestre),
        FOREIGN KEY (inscription_id) REFERENCES inscriptions(id) ON DELETE CASCADE
    )
    """)

    conn.commit()

    # Vérifier si les référentiels de démarrage sont déjà présents
    cur.execute("SELECT COUNT(*) FROM parametres")
    if cur.fetchone()[0] == 0:
        seed_referentiels(conn)

    if seed_demo:
        cur.execute("SELECT COUNT(*) FROM etudiants")
        if cur.fetchone()[0] == 0:
            seed_demo_data(conn)


def seed_referentiels(conn):
    """Peuple uniquement les paramètres et référentiels indispensables (base opérationnelle vide)."""
    cur = conn.cursor()

    # 1. Paramètres par défaut (Section 5.2, 5.3, RG5)
    cur.execute("""
    INSERT INTO parametres (
        id, devise, frais_inscription, frais_entree,
        frais_semestriel_demi_bourse, frais_semestriel_sans_bourse,
        frais_annuel_bourse_partielle, date_rentree, bareme_notes, seuil_reussite
    ) VALUES (1, '$', 300.0, 2500.0, 3500.0, 7000.0, 5000.0, 'Novembre 2026', 100.0, 60.0)
    """)

    # 2. Les 6 Campus UNASMOH (Section 1)
    campus_list = [
        (1, "Cap-Haïtien", "Rue 18 L, Cap-Haïtien, Nord, Haïti", "+509 3744-1234", 0),
        (2, "Port-de-Paix", "Rue trois Grâces, Collège Jean Price Mars n° 6 (Siège)", "+509 3811-2233", 1),
        (3, "Gonaïves", "Avenue des Dattes, Gonaïves", "+509 3922-4455", 0),
        (4, "Carrefour", "Route Nationale #2, Carrefour", "+509 3611-7788", 0),
        (5, "Port-au-Prince", "Delmas / Centre-Ville, Port-au-Prince", "+509 3411-8899", 0),
        (6, "Delmas", "Delmas 33, Port-au-Prince", "+509 3511-9900", 0),
    ]
    cur.executemany("INSERT INTO campus (id, nom, adresse, telephone, est_siege) VALUES (?, ?, ?, ?, ?)", campus_list)

    # 3. Programmes (Section 5)
    programmes = [
        (1, "Demi-bourse", "Licence avec Demi-bourse", "4 ou 5 ans", "Frais semestriel réduit à 3 500 $ (Frais d'inscription 300 $ + entrée 2 500 $)."),
        (2, "Sans demi-bourse", "Licence Standard (Sans demi-bourse)", "4 ou 5 ans", "Frais semestriel complet de 7 000 $ (Frais d'inscription 300 $ + entrée 2 500 $)."),
        (3, "Bourse partielle", "Programme à Bourse Partielle", "Annuel", "Paiement unique annuel de 5 000 $ (Frais d'inscription 300 $ + entrée 2 500 $)."),
    ]
    cur.executemany("INSERT INTO programmes (id, code, libelle, duree_ans, description) VALUES (?, ?, ?, ?, ?)", programmes)

    # 4. Filières (Section 5.1)
    filieres = [
        (1, "Sciences Informatiques", "Demi-bourse", "Faculté des Sciences Informatiques", "4 ans"),
        (2, "Sciences Infirmières", "Demi-bourse", "Faculté des Sciences de la Santé", "4 ans"),
        (3, "Génie Civil", "Demi-bourse", "Faculté de Génie et d'Architecture", "5 ans"),
        (4, "Agronomie", "Demi-bourse", "Faculté des Sciences Agronomiques", "5 ans"),
        (5, "Sciences Comptables", "Demi-bourse", "Faculté des Sciences Administratives", "4 ans"),
        (6, "Sciences de la Gestion", "Demi-bourse", "Faculté des Sciences Administratives", "4 ans"),
        (7, "Sciences Juridiques", "Demi-bourse", "Faculté de Droit", "4 ans"),
        (8, "Philosophie et Lettres", "Bourse partielle", "Faculté des Sciences de l'Éducation", "4 ans"),
        (9, "Sciences Naturelles–Chimie (Sciences de l'Éducation)", "Bourse partielle", "Faculté des Sciences de l'Éducation", "4 ans"),
        (10, "Techniques Agricoles", "Bourse partielle", "École Technique & Professionnelle", "3 ans"),
        (11, "Laboratoire Médical", "Bourse partielle", "Faculté des Sciences de la Santé", "3 ans"),
        (12, "Jardinière d'Enfant", "Bourse partielle", "École Normale & Éducation Préscolaire", "3 ans"),
    ]
    cur.executemany("INSERT INTO filieres (id, nom, programme_type, faculte, duree) VALUES (?, ?, ?, ?, ?)", filieres)

    # 5. Horaires & Loisirs
    cur.executemany("INSERT INTO horaires (libelle, plage) VALUES (?, ?)", [
        ("Semaine", "Lundi au Vendredi (Matin / Soir)"),
        ("Week-end", "Samedi & Dimanche (08h00 - 16h00)"),
    ])
    cur.executemany("INSERT INTO loisirs (libelle) VALUES (?)", [
        ("Lecture & Recherche",), ("Informatique & Programmation",), ("Sport & Football",),
        ("Musique & Chant",), ("Bénévolat & Engagement Social",), ("Débat & Art Oratoire",),
    ])

    # 6. Utilisateurs (Section 4)
    utilisateurs = [
        ("admin", "admin2026", "Direction Générale UNASMOH", "Administrateur"),
        ("agent", "agent2026", "Agent Admission Cap-Haïtien", "Agent d'inscription"),
        ("enseignant", "prof2026", "Ing. Carlory Jean", "Enseignant"),
        ("direction", "dir2026", "Rectorat Cap-Haïtien", "Direction"),
    ]
    cur.executemany("INSERT INTO utilisateurs (identifiant, mot_de_passe, nom_complet, role) VALUES (?, ?, ?, ?)", utilisateurs)

    conn.commit()
    _sync_postgres_sequences(conn)


def seed_demo_data(conn):
    """Peuple la base avec un jeu de données de démonstration (optionnel, pour tests/démo)."""
    cur = conn.cursor()
    today = date.today()

    # 7. Enseignants (RF10)
    enseignants = [
        (1, "Ing. Carlory Jean", "+509 3711-1020", "carlory.jean@unasmoh.edu.ht", "Génie Logiciel & Bases de Données"),
        (2, "Prof. Etienne George-By", "+509 3822-3040", "etienne.gb@unasmoh.edu.ht", "Systèmes d'Information & Algorithmique"),
        (3, "Dr. Stanley Orelus", "+509 3331-2748", "s.orelus@unasmoh.edu.ht", "Anatomie & Soins Infirmiers"),
        (4, "Ing. Frantzso Noël", "+509 4643-9578", "f.noel@unasmoh.edu.ht", "Résistance des Matériaux & Agronomie"),
        (5, "Me. Réginald Joseph", "+509 3655-7788", "r.joseph@unasmoh.edu.ht", "Comptabilité Générale & Droit"),
    ]
    cur.executemany("INSERT INTO enseignants (id, nom, contact, email, specialite) VALUES (?, ?, ?, ?, ?)", enseignants)

    # 8. Cours (RF9)
    cours_list = [
        (1, "INF-101", "Algorithmique et Programmation Python", 4, 60, "Semestre 1", 1, 1),
        (2, "INF-102", "Bases de Données Relationnelles (SQL)", 4, 60, "Semestre 1", 1, 2),
        (3, "INF-103", "Analyse et Conception Orientée Objet (UML)", 3, 45, "Semestre 1", 1, 1),
        (4, "INF-201", "Développement Web & Réseaux", 4, 60, "Semestre 2", 1, 2),
        (5, "SCI-101", "Anatomie et Physiologie Humaine", 4, 60, "Semestre 1", 2, 3),
        (6, "GEN-101", "Mathématiques pour l'Ingénieur", 4, 60, "Semestre 1", 3, 4),
        (7, "CPT-101", "Principes de Comptabilité Financière", 3, 45, "Semestre 1", 5, 5),
    ]
    cur.executemany("INSERT INTO cours (id, code, intitule, credits, volume_horaire, semestre, filiere_id, enseignant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", cours_list)

    # 9. Séances d'emploi du temps (Cap-Haïtien, sans conflit RG8)
    seances = [
        (1, 1, "Lundi", "08:00", "11:00", "Salle Info 1", 1, "Semaine"),
        (2, 2, "Mardi", "08:00", "11:00", "Salle Info 2", 1, "Semaine"),
        (3, 3, "Samedi", "08:30", "11:30", "Salle A-101", 1, "Week-end"),
        (4, 5, "Mercredi", "13:00", "16:00", "Labo Santé 1", 1, "Semaine"),
        (5, 6, "Jeudi", "09:00", "12:00", "Salle B-202", 1, "Semaine"),
    ]
    cur.executemany("INSERT INTO seances (id, cours_id, jour, heure_debut, heure_fin, salle, campus_id, horaire) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", seances)

    # 10. Étudiants & Inscriptions de démonstration (Focus Cap-Haïtien)
    etudiants_seed = [
        (1, "UNA-CAP-2026-001", "François", "Jeff", "2001-05-14", "M", "jeff.francois@unasmoh.edu.ht", "+509 3744-1001", "Informatique & Programmation, Lecture & Recherche"),
        (2, "UNA-CAP-2026-002", "Oravien", "Chantal", "2002-09-21", "F", "chantal.oravien@unasmoh.edu.ht", "+509 3822-2002", "Informatique & Programmation, Débat & Art Oratoire"),
        (3, "UNA-CAP-2026-003", "Noël", "Sara", "2005-11-01", "F", "sara.noel@unasmoh.edu.ht", "+509 4717-4005", "Lecture & Recherche, Musique & Chant"),
        (4, "UNA-CAP-2026-004", "Abraham", "Woodly", "2001-03-18", "F", "woodly.abraham@unasmoh.edu.ht", "+509 3331-2748", "Lecture & Recherche, Bénévolat & Engagement Social"),
        (5, "UNA-PDP-2026-005", "Jean", "Mackenson", "2003-07-08", "M", "mackenson.jean@unasmoh.edu.ht", "+509 4411-5566", "Sport & Football"),
    ]
    cur.executemany("INSERT INTO etudiants (id, matricule, nom, prenom, date_naissance, sexe, email, telephone, loisirs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", etudiants_seed)

    inscriptions_seed = [
        (1, 1, 1, 1, "Demi-bourse", "Semaine", "2026-2027", (today - timedelta(days=15)).isoformat(), "Complet", 6300.0),
        (2, 2, 1, 1, "Demi-bourse", "Week-end", "2026-2027", (today - timedelta(days=12)).isoformat(), "Complet", 6300.0),
        (3, 3, 1, 6, "Demi-bourse", "Semaine", "2026-2027", (today - timedelta(days=5)).isoformat(), "Incomplet", 6300.0),
        (4, 4, 1, 5, "Sans demi-bourse", "Semaine", "2026-2027", (today - timedelta(days=8)).isoformat(), "Complet", 9800.0),
        (5, 5, 2, 10, "Bourse partielle", "Week-end", "2026-2027", (today - timedelta(days=2)).isoformat(), "Incomplet", 7800.0),
    ]
    cur.executemany("""
        INSERT INTO inscriptions (id, etudiant_id, campus_id, filiere_id, type_programme, horaire, annee_academique, date_inscription, statut_dossier, frais_totaux_dus)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, inscriptions_seed)

    # 11. Pièces d'admission (RG2)
    pieces_seed = [
        (1, 1, 1, 1, 1, 1, 1, 1),
        (2, 2, 1, 1, 1, 1, 1, 1),
        (3, 3, 1, 1, 0, 1, 1, 1),
        (4, 4, 1, 1, 1, 1, 1, 1),
        (5, 5, 1, 0, 1, 0, 0, 1),
    ]
    cur.executemany("""
        INSERT INTO pieces_dossier (id, inscription_id, photo_id, acte_naissance, certificat_bacc, frais_inscription_paye, carte_cin_nif, fiche_admission)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, pieces_seed)

    # 12. Paiements
    paiements_seed = [
        (1, 1, (today - timedelta(days=15)).isoformat(), 300.0, "Frais d'inscription", "REC-2026-0001", "Agent Admission Cap-Haïtien"),
        (2, 1, (today - timedelta(days=14)).isoformat(), 2500.0, "Frais d'entrée", "REC-2026-0002", "Agent Admission Cap-Haïtien"),
        (3, 1, (today - timedelta(days=10)).isoformat(), 3500.0, "Frais semestriel (Demi-bourse)", "REC-2026-0003", "Agent Admission Cap-Haïtien"),
        (4, 2, (today - timedelta(days=12)).isoformat(), 2800.0, "Frais d'inscription & Frais d'entrée", "REC-2026-0004", "Agent Admission Cap-Haïtien"),
        (5, 3, (today - timedelta(days=5)).isoformat(), 300.0, "Frais d'inscription", "REC-2026-0005", "Agent Admission Cap-Haïtien"),
        (6, 4, (today - timedelta(days=8)).isoformat(), 2800.0, "Frais d'inscription & Frais d'entrée", "REC-2026-0006", "Agent Admission Cap-Haïtien"),
    ]
    cur.executemany("""
        INSERT INTO paiements (id, inscription_id, date_paiement, montant, objet, numero_recu, agent)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, paiements_seed)

    # 13. Évaluations pour les cours d'Informatique (somme pondérations = 100%)
    evaluations_seed = [
        (1, 1, "Devoir", 20.0, (today - timedelta(days=7)).isoformat(), "Normale"),
        (2, 1, "Travaux Pratiques", 30.0, (today - timedelta(days=4)).isoformat(), "Normale"),
        (3, 1, "Examen Final", 50.0, today.isoformat(), "Normale"),
        (4, 2, "Devoir", 30.0, (today - timedelta(days=5)).isoformat(), "Normale"),
        (5, 2, "Examen Final", 70.0, today.isoformat(), "Normale"),
        (6, 3, "Travaux Pratiques", 40.0, (today - timedelta(days=3)).isoformat(), "Normale"),
        (7, 3, "Examen Final", 60.0, today.isoformat(), "Normale"),
    ]
    cur.executemany("INSERT INTO evaluations (id, cours_id, type_eval, ponderation, date_eval, session) VALUES (?, ?, ?, ?, ?, ?)", evaluations_seed)

    # 14. Inscriptions aux cours & Notes pour Jeff (Complet) et Chantal (Complet)
    inscriptions_cours_seed = [
        (1, 1, 1, "Semestre 1", 89.0, "Réussi", 4),
        (2, 1, 2, "Semestre 1", 84.5, "Réussi", 4),
        (3, 1, 3, "Semestre 1", 92.0, "Réussi", 3),
        (4, 2, 1, "Semestre 1", 81.5, "Réussi", 4),
        (5, 2, 2, "Semestre 1", 55.0, "Échec", 0),
    ]
    cur.executemany("""
        INSERT INTO inscriptions_cours (id, inscription_id, cours_id, semestre, moyenne_cours, resultat, credits_acquis)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, inscriptions_cours_seed)

    notes_seed = [
        (1, 1, 1, 90.0, 1), (2, 1, 2, 85.0, 1), (3, 1, 3, 91.0, 1),
        (4, 1, 4, 81.0, 1), (5, 1, 5, 86.0, 1),
        (6, 1, 6, 95.0, 0), (7, 1, 7, 90.0, 0),
        (8, 2, 1, 80.0, 1), (9, 2, 2, 85.0, 1), (10, 2, 3, 80.0, 1),
        (11, 2, 4, 55.0, 0), (12, 2, 5, 55.0, 0),
    ]
    cur.executemany("INSERT INTO notes (id, inscription_id, evaluation_id, valeur, validee) VALUES (?, ?, ?, ?, ?)", notes_seed)

    # Résultat semestriel pour Jeff & Chantal
    cur.executemany("""
        INSERT INTO resultats (inscription_id, semestre, moyenne_semestrielle, credits_totaux, decision)
        VALUES (?, ?, ?, ?, ?)
    """, [
        (1, "Semestre 1", 88.5, 11, "Admis"),
        (2, "Semestre 1", 68.25, 4, "Admis"),
    ])

    conn.commit()
    _sync_postgres_sequences(conn)


if __name__ == "__main__":
    init_db()
    print("Base de données UNASMOH initialisée avec succès :", DB_PATH)
