"""Documentation retirée de la version publique."""
import re
import sqlite3

ANNEE_FLUX = "2019"

def _seed_flux(db_path):
    """Documentation retirée de la version publique."""
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT OR IGNORE INTO societes (id_societe, nom_societe, archive) "
        "VALUES ('soc_reg_guide', 'SCI Guide Test', 0)"
    )
    conn.execute(
        """INSERT OR IGNORE INTO biens
               (id_bien, id_societe, adresse_complete, loyer_hc_base,
                charges_base, surface_m2, statut_bien, archive)
           VALUES ('BIEN-REG-G', 'soc_reg_guide', '7 rue du Guide',
                   70000, 6000, 42.0, 'Loué', 0)"""
    )
    conn.execute(
        """INSERT OR IGNORE INTO locataires
               (id_locataire, identite_complete, id_bien_affecte,
                date_entree_bail, date_expiration_bail, statut_locataire,
                loyer_hc_bail, charges_bail, depot_garantie,
                loyer_hc_indexe, charges_actuelles)
           VALUES ('LOC-REG-G', 'Martine Guide', 'BIEN-REG-G',
                   ?, '', 'Actif', 70000, 6000, 70000, 70000, 6000)""",
        (f"{ANNEE_FLUX}-01-01",),
    )
    for mois in range(1, 4):
        conn.execute(
            """INSERT OR IGNORE INTO flux_financiers
                   (id_transaction, mois_facturation, id_locataire,
                    loyer_hc_appele, charges_appelees, total_appele,
                    total_encaisse_reel, statut_paiement)
               VALUES (?, ?, 'LOC-REG-G', 70000, 6000, 76000, 76000, 'Soldé')""",
            (f"TX-REG-G-{mois:02d}", f"{ANNEE_FLUX}-{mois:02d}"),
        )
    conn.commit()
    conn.close()

def test_guide_sans_parametre_annee_ne_leve_pas_500(app_test, db_test):
    """Documentation retirée de la version publique."""
    _seed_flux(db_test)

    reponse = app_test.get('/regularisation/guide')

    assert reponse.status_code == 200, (
        "GET /regularisation/guide sans ?annee= doit répondre 200. Un 500 ici "
        "signifie que l'année par défaut est encore une CHAÎNE : `safe_int` "
        "renvoie sa valeur par défaut telle quelle, et `get_annees_flux()` "
        "produit des chaînes (cf. docstring de ce fichier)."
    )

def test_guide_sans_parametre_annee_retient_l_annee_des_flux(app_test, db_test):
    """Documentation retirée de la version publique."""
    _seed_flux(db_test)

    corps = app_test.get('/regularisation/guide').get_data(as_text=True)

    assert f'name="annee" value="{ANNEE_FLUX}"' in corps, (
        f"le champ caché du formulaire doit porter l'année {ANNEE_FLUX}, seule "
        "présente dans les flux. S'il porte l'année courante, le correctif ne "
        "plante plus mais a changé l'année proposée au bailleur."
    )
    assert re.search(rf'<option value="{ANNEE_FLUX}"[^>]*\bselected\b', corps), (
        f"l'option {ANNEE_FLUX} du sélecteur doit être marquée `selected` — "
        "c'est ce que voit le bailleur en ouvrant l'écran."
    )

def test_guide_avec_parametre_annee_VIDE_ne_leve_pas_500(app_test, db_test):
    """Documentation retirée de la version publique."""
    _seed_flux(db_test)

    reponse = app_test.get('/regularisation/guide?annee=')

    assert reponse.status_code == 200, (
        "GET /regularisation/guide?annee= (paramètre vide) doit répondre 200 : "
        "c'est le trajet réel depuis le sélecteur d'année laissé sur « — Année — »"
    )
    assert f'name="annee" value="{ANNEE_FLUX}"' in reponse.get_data(as_text=True), (
        "un paramètre vide doit retomber sur l'année des flux, comme un "
        "paramètre absent"
    )

def test_guide_avec_parametre_annee_explicite_reste_intact(app_test, db_test):
    """Documentation retirée de la version publique."""
    _seed_flux(db_test)

    reponse = app_test.get(f'/regularisation/guide?annee={ANNEE_FLUX}')

    assert reponse.status_code == 200
    assert ANNEE_FLUX in reponse.get_data(as_text=True)
