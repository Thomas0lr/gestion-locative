'use strict';

const fs = require('fs');
const vm = require('vm');

const cas = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));

function creerElement(balise) {
  const element = {
    tagName: String(balise || '').toUpperCase(),
    children: [],
    style: {},
    className: '',
    textContent: '',
    title: '',
    parentNode: { insertBefore() {} },
    classList: { add() {}, remove() {} },
    appendChild(enfant) { this.children.push(enfant); return enfant; },
    prepend() {},
    insertBefore() {},
    setAttribute() {},
    addEventListener() {},
    contains() { return false; },
    focus() {},
    querySelectorAll() { return []; },
  };
  return element;
}

const crees = [];
const assignations = [];
const remplacements = [];

const document = {
  documentElement: creerElement('html'),
  getElementById(id) {
    if (cas.elements && cas.elements[id]) return { textContent: cas.elements[id] };
    return cas.valeur === undefined ? null : { value: cas.valeur };
  },
  querySelector(selecteur) {
    if (selecteur === '.un-espaces') return cas.barre ? barre : null;
    if (selecteur === '.un-vue-ensemble') return creerElement('div');
    return null;
  },
  createElement(balise) { const element = creerElement(balise); crees.push(element); return element; },
};

const onglet = creerElement('a');
onglet.textContent = cas.titre_onglet || '';
const barre = creerElement('nav');
barre.querySelectorAll = function () { return [onglet]; };

const contexte = vm.createContext({
  document,
  window: { location: { assign(adresse) { assignations.push(adresse); }, reload() {} } },
  location: {
    hash: cas.hash || '',
    href: 'http://localhost/page',
    pathname: cas.pathname || '/page',
    replace(adresse) { remplacements.push(adresse); },
  },
  localStorage: { getItem() { return null; }, setItem() {} },
  URL,
  URLSearchParams,
  console,
});

try {
  if (cas.tete) vm.runInContext(cas.tete, contexte, { filename: 'base.tete.js' });
  if (cas.scenario === 'adresse') {
    const sorties = cas.entrees.map((entree) => contexte.adresseLocaleSure(entree));
    process.stdout.write(JSON.stringify({ sorties }));
  } else if (cas.scenario === 'fiche') {
    cas.entrees.forEach((entree) => contexte.naviguerDepuisFiche(entree));
    process.stdout.write(JSON.stringify({ assignations }));
  } else if (cas.scenario === 'attribut') {

    contexte.alert = function () {};
    contexte.__ceci = { value: cas.valeur };
    vm.runInContext('(function () { ' + cas.code + ' }).call(__ceci);', contexte, { filename: 'attribut.js' });
    process.stdout.write(JSON.stringify({ assignations }));
  } else if (cas.scenario === 'menus') {
    vm.runInContext(cas.script, contexte, { filename: 'menus_espaces.js' });
    const liens = {};
    crees.filter((element) => element.tagName === 'A').forEach((element) => {
      liens[element.textContent] = Object.prototype.hasOwnProperty.call(element, 'href') ? element.href : null;
    });
    process.stdout.write(JSON.stringify({ liens }));
  } else if (cas.scenario === 'vue') {
    vm.runInContext(cas.script, contexte, { filename: 'vue_ensemble_unifiee.js' });
    process.stdout.write(JSON.stringify({ remplacements }));
  } else {
    throw new Error('scenario inconnu : ' + cas.scenario);
  }
} catch (erreur) {
  process.stdout.write(JSON.stringify({ erreur: String((erreur && erreur.stack) || erreur) }));
  process.exit(3);
}
