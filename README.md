# UNASMOH Cap-Haïtien — Version Cloud (GitHub + Render)

**Version :** 1.0 Cloud — 2026  
**Basé sur le Cahier des charges :** Promotion 2021-2026 des étudiants en Sciences Informatiques (Préparé par : Etienne George-By)

---

## 0. Déploiement Rapide sur GitHub + Render (Blueprint)

Ce dépôt est configuré pour un déploiement automatique avec **Render Managed PostgreSQL** via `render.yaml` :

1. **Créer un dépôt sur GitHub** (ex. `unasmoh-cap-haitien`), puis pousser ce dossier :
   ```bash
   git remote add origin https://github.com/<votre-compte>/unasmoh-cap-haitien.git
   git branch -M main
   git push -u origin main
   ```
2. **Déployer sur Render** :
   - Connectez-vous sur [render.com](https://render.com) → **New +** → **Blueprint**.
   - Sélectionnez votre dépôt GitHub `unasmoh-cap-haitien`.
   - Render détecte `render.yaml` et crée automatiquement :
     - La base de données PostgreSQL (`unasmoh-db`),
     - Le service web Python (`unasmoh-cap-haitien`) avec `DATABASE_URL` et `SECRET_KEY` configurés,
     - Le contrôle de santé sur `/health`.
3. **Test en local (optionnel)** :
   ```bash
   pip install -r requirements.txt
   python app.py
   ```
   Accédez à `http://127.0.0.1:5050` (utilise SQLite `unasmoh.db` automatiquement si `DATABASE_URL` n'est pas défini).

---

## 1. Manuel d'Utilisation Rapide

### Lancement de l'application
1. Double-cliquez sur **`lancer_unasmoh.bat`** (Windows), ou exécutez dans un terminal :
   ```powershell
   cd "c:\Users\pc\Documents\Python\UNASMOH_CAP_HAITIEN"
   python app.py
   ```
2. Accédez à **`http://127.0.0.1:5050`** dans votre navigateur.

### Parcours Utilisateurs
- **Candidat / Étudiant (Site Public)** :
  - Consulte les filières (Demi-bourse 4-5 ans, Bourse partielle), la grille des frais, les horaires (Semaine / Week-end) et les 6 pièces d'admission.
  - Remplit le formulaire de **Demande d'Admission en Ligne** avec calcul automatique des frais (**RF1–RF3**) et contrôle anti-doublon (**RG1**).
  - Consulte son dossier, ses cours, ses notes et imprime son **Relevé de Notes Officiel (PDF)** via son matricule (ex: `UNA-CAP-2026-001`).
- **Portail Administration / Gestion (Bouton « Portail Administration » en haut à droite)** :
  - **Tableau de Bord (Direction)** : Vue synthétique des inscrits par campus, dossiers complets/incomplets, recettes et réussite par cours.
  - **Inscriptions & Dossiers (Agent)** : Filtres par campus/filière/horaire/statut (**RF6**), coches des **6 pièces d'admission** (**RF4/RG2**), suivi des paiements & reçus avec contrôle du solde (**RF5/RG4**), Export **CSV** (**RF7**).
  - **Cours & Affectations (RF9, RF12, RG3)** : Création de cours et inscription des étudiants (refusée automatiquement si le dossier est `Incomplet` selon **RG3**).
  - **Enseignants & Emploi du Temps (RF10, RF11, RG8)** : Planification des séances avec blocage automatique en cas de conflit de salle ou d'enseignant (**RG8**).
  - **Évaluations, Notes & Audit (RF13–RF16, RG5–RG9)** : Pondérations à 100%, calcul automatique des moyennes et crédits acquis (seuil 60/100), validation/verrouillage des notes et journalisation de toute modification administrative (**RG9**).
  - **Administration (RF8)** : Modification des tarifs (300 $, 2 500 $, 3 500 $, 7 000 $, 5 000 $), date de rentrée, seuil de réussite, ajout de campus et filières.

---

## 2. Dossier de Conception UML (Section 13)

### Cas d'Utilisation (4 acteurs, 11 cas principaux)
- **Agent d'inscription** : Inscrire un étudiant, Suivre les pièces, Enregistrer un paiement, Consulter les inscrits.
- **Étudiant** : Remplir la demande d'admission, Consulter ses notes, Éditer/Imprimer son relevé.
- **Enseignant** : Consulter ses cours et son emploi du temps, Saisir les notes de ses cours.
- **Administrateur / Direction** : Gérer filières et tarifs, Gérer cours et horaires, Valider/Verrouiller les notes, Consulter les statistiques.

### Diagramme de Classes (Résumé)
- `Etudiant` (1) ──effectue──> (0..*) `Inscription` (*) ──concerne──> (1) `Filiere` (*) ──relève de──> (1) `Programme`
- `Inscription` (1) ──exige──> (6) `PieceDossier` & (0..*) `Paiement`
- `Enseignant` (1) ──enseigne──> (0..*) `Cours` (1) ──planifie──> (0..*) `Seance`
- `Cours` (1) ──comporte──> (0..*) `Evaluation` (1) ──donne──> (0..*) `Note` <──obtenue par── `Etudiant`
- `InscriptionCours` conserve `moyenne_cours`, `resultat`, `credits_acquis` ; `JournalNotes` trace les modifications après validation.

### Diagramme de Séquence — Inscription sans Doublon (RG1)
1. L'Agent ou le Candidat saisit les informations sur le formulaire.
2. Le formulaire valide la syntaxe des noms, de l'e-mail et les champs obligatoires (**RF2**).
3. Le système interroge SQLite (`idx_etudiant_unique_rg1`) sur `(nom, prénom, date_naissance)`.
4. Si doublon détecté : refus immédiat avec affichage du matricule existant.
5. Sinon : calcul automatique des frais (**RF3**), création de l'étudiant, de l'inscription et des 6 pièces (`Incomplet`), puis retour du matricule généré.
