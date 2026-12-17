
(function () {
  var barre = document.querySelector('.un-espaces');
  var brutGroupes = document.getElementById('navigation-unifiee-data');
  var brutMenus = document.getElementById('navigation-menus-data');
  if (!barre || !brutGroupes || !brutMenus) return;
  var groupes, menus;
  try { groupes = JSON.parse(brutGroupes.textContent); menus = JSON.parse(brutMenus.textContent); } catch (e) { return; }

  var lien = function (l, classe) {
    var a = document.createElement('a');
    if (adresseLocaleSure(l.url)) a.href = l.url;   
    a.textContent = l.libelle;
    if (classe) a.className = classe;
    if (l.precision) a.title = l.precision;
    return a;
  };

  var onglets = barre.querySelectorAll(':scope > a:not(.un-gerer)');
  groupes.forEach(function (groupe, rang) {
    var onglet = onglets[rang];
    if (!onglet || onglet.textContent.trim() !== groupe.titre) return;
    var index = {};
    groupe.liens.forEach(function (l) { index[l.id] = l; });

    var menu = document.createElement('div');
    menu.className = 'un-menu';
    menu.setAttribute('aria-label', 'Sous-menus de ' + groupe.titre);
    var colonnes = document.createElement('div');
    colonnes.className = 'un-menu-colonnes';
    (menus.rubriques[groupe.id] || []).forEach(function (rubrique) {
      var bloc = document.createElement('section');
      var titre = document.createElement('p');
      titre.className = 'un-menu-titre';
      titre.textContent = rubrique[0];
      bloc.appendChild(titre);
      rubrique[1].forEach(function (cle) { if (index[cle]) bloc.appendChild(lien(index[cle])); });
      if (bloc.children.length > 1) colonnes.appendChild(bloc);
    });

    if (!colonnes.children.length) return;
    menu.appendChild(colonnes);
    if (menus.fonctions[groupe.id]) {
      var tout = lien({ url: menus.fonctions[groupe.id], libelle: 'Toutes les fonctions de ' + groupe.titre }, 'un-menu-tout');
      menu.appendChild(tout);
    }

    var cadre = document.createElement('div');
    cadre.className = 'un-onglet';
    onglet.parentNode.insertBefore(cadre, onglet);
    cadre.appendChild(onglet);
    cadre.appendChild(menu);
    onglet.setAttribute('aria-haspopup', 'true');

    var placer = function () {
      menu.style.left = '0px';
      var largeur = menu.offsetWidth, gauche = cadre.getBoundingClientRect().left;
      var maxi = document.documentElement.clientWidth - 16;
      var decalage = Math.min(0, maxi - (gauche + largeur));
      menu.style.left = Math.max(decalage, 16 - gauche) + 'px';
    };
    cadre.addEventListener('mouseenter', placer);
    cadre.addEventListener('focusin', placer);
    cadre.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { onglet.focus(); cadre.classList.add('un-menu-ferme'); }
    });
    cadre.addEventListener('mouseleave', function () { cadre.classList.remove('un-menu-ferme'); });
    cadre.addEventListener('focusout', function (e) { if (!cadre.contains(e.relatedTarget)) cadre.classList.remove('un-menu-ferme'); });
  });
})();
