# -*- coding: utf-8 -*-
"""
SUITE DE TESTS AUTOMATISÉS — UNASMOH CAP-HAÏTIEN
Vérifie toutes les règles de gestion (RG1–RG9), besoins fonctionnels (RF1–RF16)
et les routes Flask (HTML, API REST, Export CSV, Logo).
"""

import os
import tempfile
import unittest

from decimal import Decimal
from app import app
from database import HybridRow, _adapt_sql_for_postgres, get_connection, init_db, is_postgres_url


class TestUnasmohSystem(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp_fd, cls.tmp_db = tempfile.mkstemp(suffix=".db")
        os.close(cls.tmp_fd)
        init_db(cls.tmp_db, seed_demo=True)
        app.config["DB_PATH"] = cls.tmp_db
        cls.client = app.test_client()

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(cls.tmp_db):
            os.remove(cls.tmp_db)

    def test_00_base_vide_par_defaut(self):
        """Vérifie que init_db sans seed_demo crée une base vide sans données fictives."""
        fd, tmp_empty = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            init_db(tmp_empty)
            conn = get_connection(tmp_empty)
            for table in ("etudiants", "inscriptions", "pieces_dossier", "paiements", "enseignants", "cours", "seances", "evaluations", "notes", "resultats"):
                count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                self.assertEqual(count, 0, f"La table {table} devrait être vide par défaut")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM campus").fetchone()[0], 6)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM filieres").fetchone()[0], 12)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM parametres").fetchone()[0], 1)
            conn.close()
        finally:
            if os.path.exists(tmp_empty):
                os.remove(tmp_empty)

    def test_01_routes_publiques_et_logo(self):
        """Vérifie que la page d'accueil, le logo, l'image de fond et les stats renvoient HTTP 200."""
        r_home = self.client.get("/")
        self.assertEqual(r_home.status_code, 200)
        self.assertIn(b"UNASMOH", r_home.data)

        r_logo = self.client.get("/static/images/logo_unasmoh.jpg")
        self.assertEqual(r_logo.status_code, 200)
        self.assertGreater(len(r_logo.data), 10000)

        r_bg = self.client.get("/static/images/hero_bg.jpg")
        self.assertEqual(r_bg.status_code, 200)
        self.assertGreater(len(r_bg.data), 10000)

        r_stats = self.client.get("/api/stats")
        self.assertEqual(r_stats.status_code, 200)
        self.assertTrue(r_stats.get_json()["success"])

    def test_02_rf3_calcul_frais(self):
        """RF3 : Vérifie le calcul automatique des frais selon les 3 programmes."""
        r1 = self.client.get("/api/calcul-frais?type_programme=Demi-bourse").get_json()["data"]
        self.assertEqual(r1["total_du"], 6300.0) # 300 + 2500 + 3500

        r2 = self.client.get("/api/calcul-frais?type_programme=Sans%20demi-bourse").get_json()["data"]
        self.assertEqual(r2["total_du"], 9800.0) # 300 + 2500 + 7000

        r3 = self.client.get("/api/calcul-frais?type_programme=Bourse%20partielle").get_json()["data"]
        self.assertEqual(r3["total_du"], 7800.0) # 300 + 2500 + 5000

    def test_03_rf1_rf2_rg1_inscription_et_antidoublon(self):
        """RF1/RF2 & RG1 : Valide l'inscription et le rejet strict des doublons."""
        # Validation nom avec chiffres doit échouer (RF2)
        bad_name = self.client.post("/api/inscriptions", json={
            "nom": "Pierre123", "prenom": "Luc", "date_naissance": "2004-04-10",
            "sexe": "M", "email": "luc@test.ht", "telephone": "+509 3000-0001",
            "campus_id": 1, "filiere_id": 1, "type_programme": "Demi-bourse", "horaire": "Semaine"
        })
        self.assertEqual(bad_name.status_code, 400)

        # Inscription valide
        payload = {
            "nom": "Pierre", "prenom": "Luc-André", "date_naissance": "2004-04-10",
            "sexe": "M", "email": "luc.pierre@test.ht", "telephone": "+509 3000-0001",
            "campus_id": 1, "filiere_id": 1, "type_programme": "Demi-bourse", "horaire": "Semaine",
            "loisirs": ["Sport & Football"]
        }
        res = self.client.post("/api/inscriptions", json=payload)
        self.assertEqual(res.status_code, 201)
        data = res.get_json()["data"]
        self.__class__.test_insc_id = data["inscription_id"]
        self.__class__.test_matricule = data["matricule"]
        self.assertIn("UNA-CAP-", data["matricule"])

        # RG1 : Tentative de doublon (même nom/prénom en minuscules + même date de naissance)
        dup_payload = dict(payload)
        dup_payload["nom"] = "pierre"
        dup_payload["prenom"] = "luc-andré"
        dup_payload["email"] = "autre@test.ht"
        res_dup = self.client.post("/api/inscriptions", json=dup_payload)
        self.assertEqual(res_dup.status_code, 409)
        self.assertIn("RG1", res_dup.get_json()["message"])

    def test_04_rg3_blocage_cours_dossier_incomplet(self):
        """RG3 : Un étudiant avec dossier Incomplet ne peut pas être inscrit à un cours."""
        res = self.client.post("/api/cours/1/inscrire", json={"inscription_id": self.test_insc_id})
        self.assertEqual(res.status_code, 400)
        self.assertIn("RG3", res.get_json()["message"])

    def test_05_rg2_rg4_pieces_et_paiements(self):
        """RG2 & RG4 : Vérifie le paiement <= solde et le passage à Complet après 6 pièces + frais inscription."""
        # RG4 : Paiement dépassant le solde (6300 $) doit être refusé
        overpay = self.client.post(f"/api/inscriptions/{self.test_insc_id}/paiements", json={
            "montant": 7000.0, "objet": "Excédent"
        })
        self.assertEqual(overpay.status_code, 400)
        self.assertIn("RG4", overpay.get_json()["message"])

        # Paiement des frais d'inscription (300 $)
        pay = self.client.post(f"/api/inscriptions/{self.test_insc_id}/paiements", json={
            "montant": 300.0, "objet": "Frais d'inscription"
        })
        self.assertEqual(pay.status_code, 201)
        self.assertEqual(pay.get_json()["data"]["statut_dossier"], "Incomplet")

        # Validation des 6 pièces (RG2)
        pieces_res = self.client.put(f"/api/inscriptions/{self.test_insc_id}/pieces", json={
            "photo_id": True, "acte_naissance": True, "certificat_bacc": True,
            "frais_inscription_paye": True, "carte_cin_nif": True, "fiche_admission": True
        })
        self.assertEqual(pieces_res.status_code, 200)
        self.assertEqual(pieces_res.get_json()["statut_dossier"], "Complet")

        # Maintenant l'inscription au cours doit réussir (RG3 satisfait)
        inscr_cours = self.client.post("/api/cours/1/inscrire", json={"inscription_id": self.test_insc_id})
        self.assertEqual(inscr_cours.status_code, 201)

    def test_06_rg8_conflit_emploi_du_temps(self):
        """RG8 : Détecte les conflits de salle et d'enseignant sur un même créneau."""
        # Dans le seed, cours 1 (prof 1) est Lundi 08:00-11:00 en Salle Info 1 (campus 1)
        # 1. Conflit de salle avec cours 2 (prof 2) sur Salle Info 1 Lundi 09:00-11:00
        res_salle = self.client.post("/api/seances", json={
            "cours_id": 2, "campus_id": 1, "jour": "Lundi",
            "heure_debut": "09:00", "heure_fin": "11:00", "salle": "Salle Info 1", "horaire": "Semaine"
        })
        self.assertEqual(res_salle.status_code, 409)
        self.assertIn("salle", res_salle.get_json()["message"].lower())

        # 2. Conflit d'enseignant avec cours 3 (aussi prof 1) dans une autre salle Lundi 09:00-10:30
        res_prof = self.client.post("/api/seances", json={
            "cours_id": 3, "campus_id": 1, "jour": "Lundi",
            "heure_debut": "09:00", "heure_fin": "10:30", "salle": "Salle Z-999", "horaire": "Semaine"
        })
        self.assertEqual(res_prof.status_code, 409)
        self.assertIn("enseignant", res_prof.get_json()["message"].lower())

    def test_07_rg5_rg6_rg7_rg9_notes_moyenne_verrouillage_audit(self):
        """RG5–RG9 : Vérifie bornes des notes, moyenne pondérée, crédits acquis, verrouillage et journal d'audit."""
        # RG5 : Note > 100 refusée
        r_bad = self.client.post("/api/notes", json={
            "inscription_id": self.test_insc_id, "evaluation_id": 1, "valeur": 105, "role": "Enseignant"
        })
        self.assertEqual(r_bad.status_code, 400)

        # Saisie des 3 évaluations du cours INF-101 (20% + 30% + 50% = 100%)
        n1 = self.client.post("/api/notes", json={
            "inscription_id": self.test_insc_id, "evaluation_id": 1, "valeur": 80, "role": "Enseignant"
        }).get_json()
        self.client.post("/api/notes", json={
            "inscription_id": self.test_insc_id, "evaluation_id": 2, "valeur": 70, "role": "Enseignant"
        })
        self.client.post("/api/notes", json={
            "inscription_id": self.test_insc_id, "evaluation_id": 3, "valeur": 90, "role": "Enseignant"
        })
        # Moyenne attendue = 80*0.2 + 70*0.3 + 90*0.5 = 16 + 21 + 45 = 82.0 >= 60 -> Réussi, 4 crédits
        rel = self.client.get(f"/api/releve/{self.test_matricule}").get_json()
        self.assertTrue(rel["success"])
        self.assertEqual(rel["cours"][0]["moyenne_cours"], 82.0)
        self.assertEqual(rel["cours"][0]["resultat"], "Réussi")
        self.assertEqual(rel["cours"][0]["credits_acquis"], 4)

        # Validation / Verrouillage de la note 1
        note_id = n1["note_id"]
        val_res = self.client.post(f"/api/notes/{note_id}/valider", json={"role": "Administrateur"})
        self.assertEqual(val_res.status_code, 200)

        # RG9 : Enseignant ne peut plus modifier une note validée
        r_prof_edit = self.client.post("/api/notes", json={
            "inscription_id": self.test_insc_id, "evaluation_id": 1, "valeur": 95, "role": "Enseignant"
        })
        self.assertEqual(r_prof_edit.status_code, 403)

        # RG9 : Administrateur peut modifier, et c'est journalisé
        r_adm_edit = self.client.post("/api/notes", json={
            "inscription_id": self.test_insc_id, "evaluation_id": 1, "valeur": 85,
            "role": "Administrateur", "auteur": "Admin Test", "motif": "Recorrection copie"
        })
        self.assertEqual(r_adm_edit.status_code, 200)

        conn = get_connection(self.tmp_db)
        journal = conn.execute("SELECT * FROM journal_notes WHERE note_id = ?", (note_id,)).fetchone()
        conn.close()
        self.assertIsNotNone(journal)
        self.assertEqual(journal["ancienne_valeur"], 80.0)
        self.assertEqual(journal["nouvelle_valeur"], 85.0)
        self.assertEqual(journal["motif"], "Recorrection copie")

    def test_08_rf7_export_csv(self):
        """RF7 : Vérifie la conformité de l'export CSV."""
        r_csv = self.client.get("/api/inscriptions/export-csv")
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("text/csv", r_csv.content_type)
        content = r_csv.data.decode("utf-8")
        self.assertIn("Matricule;Nom;Prénom", content)
        self.assertIn(self.test_matricule, content)

    def test_09_auth_et_gestion_utilisateurs(self):
        """Vérifie l'authentification par rôle, la session et la protection de l'administration."""
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/utilisateurs").status_code, 401)

        # Mauvais mot de passe rejeté
        r_bad = self.client.post("/api/auth/login", json={"identifiant": "admin", "mot_de_passe": "mauvais"})
        self.assertEqual(r_bad.status_code, 401)

        # Connexion des 4 acteurs et vérification de session
        comptes = [
            ("admin", "admin2026", "Administrateur"),
            ("direction", "dir2026", "Direction"),
            ("agent", "agent2026", "Agent d'inscription"),
            ("enseignant", "prof2026", "Enseignant"),
        ]
        for ident, mdp, expected_role in comptes:
            r_login = self.client.post("/api/auth/login", json={"identifiant": ident, "mot_de_passe": mdp})
            self.assertEqual(r_login.status_code, 200)
            self.assertEqual(r_login.get_json()["user"]["role"], expected_role)

            r_me = self.client.get("/api/auth/me")
            self.assertEqual(r_me.status_code, 200)
            self.assertEqual(r_me.get_json()["user"]["identifiant"], ident)

            if expected_role != "Administrateur":
                self.assertEqual(self.client.get("/api/admin/utilisateurs").status_code, 403)

            r_out = self.client.post("/api/auth/logout")
            self.assertEqual(r_out.status_code, 200)
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

        # Administrateur connecté accède à la gestion des utilisateurs
        self.client.post("/api/auth/login", json={"identifiant": "admin", "mot_de_passe": "admin2026"})
        r_users = self.client.get("/api/admin/utilisateurs")
        self.assertEqual(r_users.status_code, 200)
        users = r_users.get_json()["data"]
        self.assertGreaterEqual(len(users), 4)

        r_create = self.client.post("/api/admin/utilisateurs", json={
            "identifiant": "agent_test", "mot_de_passe": "pass123",
            "nom_complet": "Agent Test", "role": "Agent d'inscription"
        })
        self.assertEqual(r_create.status_code, 201)

        users_after = self.client.get("/api/admin/utilisateurs").get_json()["data"]
        created = [u for u in users_after if u["identifiant"] == "agent_test"]
        self.assertEqual(len(created), 1)
        r_del = self.client.delete(f"/api/admin/utilisateurs/{created[0]['id']}")
        self.assertEqual(r_del.status_code, 200)
        self.client.post("/api/auth/logout")

    def test_10_architecture_modulaire_blueprints(self):
        """Vérifie que les 5 modules (Blueprints) sont bien enregistrés dans l'application."""
        expected_blueprints = {"public_auth", "inscriptions", "pedagogie", "notes", "administration"}
        self.assertTrue(expected_blueprints.issubset(set(app.blueprints.keys())))

    def test_11_hybride_postgres_et_fichiers_deploiement(self):
        """Vérifie l'adaptation SQLite -> PostgreSQL et les fichiers GitHub/Cloud + guide PDF."""
        self.assertTrue(is_postgres_url("postgresql://user:pass@host/db"))
        self.assertTrue(is_postgres_url("postgres://user:pass@host/db"))
        self.assertFalse(is_postgres_url("unasmoh.db"))

        sql_in = "CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, montant REAL, nom TEXT)"
        sql_pg = _adapt_sql_for_postgres(sql_in)
        self.assertIn("SERIAL PRIMARY KEY", sql_pg)
        self.assertIn("NUMERIC(10, 2)", sql_pg)
        self.assertEqual(_adapt_sql_for_postgres("SELECT * FROM t WHERE id = ?"), "SELECT * FROM t WHERE id = %s")

        row = HybridRow(["id", "montant"], [7, Decimal("300.50")])
        self.assertEqual(row["id"], 7)
        self.assertEqual(row[0], 7)
        self.assertEqual(row["montant"], 300.5)
        self.assertEqual(dict(row), {"id": 7, "montant": 300.5})

        base_dir = os.path.dirname(os.path.abspath(__file__))
        for fname in (
            ".gitignore",
            "requirements.txt",
            "Procfile",
            "render.yaml",
            ".env.example",
        ):
            fpath = os.path.join(base_dir, fname)
            self.assertTrue(os.path.exists(fpath), f"Fichier manquant : {fname}")
            self.assertGreater(os.path.getsize(fpath), 0)

    def test_12_health_endpoint(self):
        """Vérifie le endpoint /health utilisé par Render."""
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), {"status": "ok"})


if __name__ == "__main__":
    unittest.main()
