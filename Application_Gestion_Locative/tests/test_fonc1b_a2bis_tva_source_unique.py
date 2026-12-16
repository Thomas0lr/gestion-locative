"""Documentation retirée de la version publique."""
import html
import re

import pytest

CAS = [(50505, '50,51'), (105, '0,11')]

def _document():
    return {
        'code': 'quittance', 'libelle': 'Quittance', 'titre': 'QUITTANCE DE LOYER',
        'appele': 56200, 'paye': 56200, 'recu': 56200, 'reste_loyer': 0, 'versement_ouverture': 0,
        'mention_imputation': '', 'remises': [], 'remboursements': [], 'solde_compte': 0, 'statut': 'Soldé',
        'libelle_provisions': 'Provision pour charges', 'identifiant_fiscal_local': '',
        'bilan': {'solde_anterieur': 0, 'periode': 56200, 'total': 56200, 'regle': 56200, 'net': 0}, 'reprise_depuis': '',
        'solde_anterieur': 0, 'regularisations': [],
    }

def _flux(loyer):
    return {
        'id_transaction': 'Q-2026-03-12', 'id_locataire': 12, 'mois_facturation': '2026-03',
        'numero_quittance': 'Q-2026-03-12', 'date_encaissement': '2026-03-09',
        'loyer_hc_appele': loyer, 'charges_appelees': 3400,
        'nom_societe': 'SCI Exemple', 'forme_juridique': 'Société civile immobilière', 'capital_social': 100000,
        'adresse_siege': "1 rue de l'Exemple, 99999 Ville-Exemple", 'rcs': '', 'greffe': 'Exempleville',
        'representant_legal': 'M. A.B.', 'siret': '99999999999999',
        'identite_complete': 'Mme C.D.', 'email_contact': 'locataire@example.invalid',
        'adresse_complete': '2 rue du Modèle, 99999 Ville-Exemple', 'type_lot': 'Appartement',
        'regime_location': 'Meublé', 'surface_m2': 42, 'dpe_classe': 'D', 'zone_tendue': 1,
        'irl_date_revision': '2026-01-01', 'irl_valeur': 102.11, 'irl_trimestre': 'T3 2025',
        'type_activite_lmnp': 'LMNP', 'taux_tva': 10.0,
        'document_paiement': _document(),
    }

def _texte_gabarit(app_test, gabarit, loyer):
    from flask import render_template
    app = app_test.application if hasattr(app_test, 'application') else app_test
    with app.test_request_context():
        sortie = render_template(gabarit, t=_flux(loyer), today='10/03/2026', qr_base64=None, code_verification='')
    sans_balises = re.sub(r'<[^>]+>', ' ', html.unescape(sortie))
    return re.sub(r'\s+', ' ', sans_balises)

@pytest.mark.parametrize('loyer, tva', CAS)
def test_quittance_pdf_imprime_la_tva_de_la_source_unique(app_test, loyer, tva):
    texte = _texte_gabarit(app_test, 'quittance_pdf.html', loyer)
    assert re.search(rf'TVA 10% {tva} €(?!\d)', texte), 'ligne TVA rendue : ' + texte[texte.find('TVA'):texte.find('TVA') + 40]

@pytest.mark.parametrize('loyer, tva', CAS)
def test_apercu_de_la_quittance_imprime_la_tva_de_la_source_unique(app_test, loyer, tva):
    texte = _texte_gabarit(app_test, 'quittance_apercu.html', loyer)
    assert re.search(rf'TVA 10% {tva} €(?!\d)', texte), 'ligne TVA rendue : ' + texte[texte.find('TVA'):texte.find('TVA') + 40]

@pytest.mark.parametrize('loyer, tva', CAS)
def test_avis_d_echeance_calcule_la_tva_de_la_source_unique(loyer, tva, monkeypatch):
    from routes.locatif import avis
    monkeypatch.setattr(avis, 'get_montants_appel_locataire', lambda loc: (loyer, 0))
    montants = avis._calculer_montants_avis({'type_activite_lmnp': 'LMNP', 'taux_tva': 10.0, 'solde_report': 0})
    assert montants['tva_centimes'] == int(tva.replace(',', ''))
    assert montants['loyer_ttc'] == loyer + int(tva.replace(',', ''))
