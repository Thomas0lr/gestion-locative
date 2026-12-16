"""Documentation retirée de la version publique."""
from __future__ import annotations

from flask import Blueprint, jsonify

bp = Blueprint('api_ia', __name__)

@bp.route('/api/ia/statut', methods=['GET'])
def ia_statut() -> tuple:
    """Documentation retirée de la version publique."""
    try:
        from services.bootstrap_ollama import get_etat_bootstrap
        etat = get_etat_bootstrap()
    except Exception as exc:  # noqa: BLE001
        etat = {
            'statut': 'inconnu',
            'modele_actif': None,
            'modele_cible': None,
            'progression_pct': None,
            'message': f"Etat IA indisponible : {exc}",
        }

    reponse = {
        'statut': etat.get('statut') or 'inconnu',
        'modele_actif': etat.get('modele_actif'),
        'modele_cible': etat.get('modele_cible'),
        'progression_pct': etat.get('progression_pct'),
        'message': etat.get('message'),
    }
    return jsonify(reponse), 200
