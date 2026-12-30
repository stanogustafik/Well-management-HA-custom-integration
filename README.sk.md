<p align="center">
  <img src="docs/logo.png" width="128" alt="Zapny Well">
</p>

<h1 align="center">Zapny Well</h1>

<p align="center">
  <a href="README.md">English</a> · Slovensky · <a href="https://zapny.eu">zapny.eu</a>
</p>

<p align="center">
  <a href="https://www.home-assistant.io/integrations/marketplace/"><img src="https://img.shields.io/badge/Marketplace-Custom-orange.svg" alt="Marketplace: custom repository"></a>
  <a href="https://github.com/zapny-ha/zapny-well/releases"><img src="https://img.shields.io/github/v/release/zapny-ha/zapny-well" alt="Vydanie"></a>
</p>

**Zapny Well** je integrácia pre Home Assistant, ktorá rozhoduje, kedy môže bežať čerpadlo v studni, aby slabá studňa nebola preťažená ani nevyužitá. Plní nádrž, chráni čerpadlá a vždy povie, prečo je čerpadlo zapnuté alebo vypnuté.

Patrí k nej karta na nástenku [Zapny Well Card](https://github.com/zapny-ha/zapny-well-card).

> [!WARNING]
> Toto je skorá verzia. Nenahrádza hardvérovú ochranu proti chodu nasucho: ak Home Assistant zlyhá, integrácia čerpadlo nevypne.

## Inštalácia

Potrebuje Home Assistant 2025.7 alebo novší.

1. Otvorte **Nastavenia → Marketplace**, zvoľte **Pridať z odkazu** a vložte `https://github.com/zapny-ha/zapny-well`.
2. Nainštalujte **Zapny Well** a reštartujte Home Assistant.
3. Otvorte **Nastavenia → Zariadenia a služby → Pridať integráciu** a vyberte **Zapny Well**.
4. Vyberte, odkiaľ beriete vodu. Dialóg sa potom opýta len na to, čo váš systém potrebuje.

| Zdroj vody | Čo integrácia robí |
| --- | --- |
| Studňa, ktorá je sama zásobárňou | Chráni čerpadlo pred chodom nasucho |
| Studňa s nádržou | Plní nádrž a vie chrániť aj čerpadlo za ňou |
| Nádrž na dažďovú vodu | Chráni čerpadlo za nádržou |

Studňa s nádržou môže mať vlastný názov, napríklad „Vrt“. Môžete pridať viac systémov a k jednej nádrži viac studní. Neskoršie zmeny urobíte v ponuke záznamu (tri bodky), v položke na zmenu konfigurácie.

V Home Assistante 2026.10 a staršom pridajte ten istý odkaz v HACS cez **Vlastné repozitáre**, typ **Integration**.

Ak ste používali **verziu 0.6 alebo staršiu**, postupujte podľa časti [Prechod z verzie 0.6](#prechod-z-verzie-06). Ak ste používali verziu 0.1, integráciu odstráňte a pridajte znova.

## Prechod z verzie 0.6

Technický názov sa zmenil z `well_management` na `zapny_well`. Home Assistant to považuje za inú integráciu, preto treba váš systém raz preniesť. Nastavenia, rozvrh závlahy, ID entít, história, názvy aj oblasti zostanú.

1. Reštartujte Home Assistant a až potom v Marketplace aktualizujte **Zapny Well** aj **Zapny Well Card**. Bez reštartu môže Marketplace hlásiť, že nenašiel `manifest.json`.
2. Znova reštartujte Home Assistant. Do ďalšieho kroku beží váš systém pod starým názvom.
3. Otvorte **Nastavenia → Zariadenia a služby → Pridať integráciu**, vyberte **Zapny Well** a potom **Prevziať môj systém**. Starý záznam sami nemažte, prišli by ste o nastavenia.
4. Vo vlastných automatizáciách a skriptoch zmeňte akcie, napríklad `well_management.run_program` na `zapny_well.run_program`.
5. Keď všetko funguje, môžete zmazať priečinok `custom_components/well_management`. Marketplace ho tam nechá.

## Prvé kroky

Nové čerpadlo začína v stave **Len sleduje**. Integrácia všetko vyhodnocuje a ukazuje, čo by urobila, ale čerpadla sa nedotkne.

1. Niekoľko cyklov plnenia sledujte senzor **Stav** a porovnajte ho s tým, čo očakávate.
2. Vypnite staré automatizácie čerpadla. Jeden spínač nesmú riadiť dvaja naraz.
3. Nastavte **Riadenie** na **Riadi**.

## Snímače hladiny

Studňa aj nádrž môžu mať číselný snímač (výška, vzdialenosť od vrchu, percentá alebo litre), spodný a horný plavák, v ľubovoľnej kombinácii.

- Platí prísnejší údaj: suchý spodný plavák vypne čerpadlo, nech je číslo akékoľvek.
- Keď vypadne číslo, prevezmú to plaváky. Ak nestačia, čerpadlo sa vypne.
- Ak si snímače odporujú, napríklad „plná“ a „suchá“ naraz, po dvoch minútach sa v opravách zobrazí, ktorý je podozrivý, a zapne sa senzor **Problém**. Zatiaľ platí bezpečnejší údaj.
- Ak meriate prítok aj odber nádrže, zaseknutý plavák sa odhalí podľa pretečenej vody.
- Kým snímač neopravíte, môžete zapnúť jeho prepínač **Ignorovať**. Nedovolí to, ak by čerpadlo už nič nechránilo.

## Vlastnosti čerpadla

Všetky sú nepovinné.

- **Spínač:** bez neho sa čerpadlo len sleduje.
- **Má vlastnú ochranu proti chodu nasucho:** chýbajúci prietok sa zobrazí, ale čerpadlo nezablokuje. Hladina vypnutia platí stále.
- **Zastaví sa samo** (plavákový ventil, tlakový spínač, frekvenčný menič): stav „zapnuté bez prietoku“ je normálny.

Čerpadlo, ktoré berie vodu priamo pre záhradu, integrácia nikdy sama nespustí. Znova ho zapne, len ak ho predtým sama vypla a čerpadlo sa vie samo zastaviť.

## Stratégie

| Stratégia | Zapne | Vypne | Pre koho |
| --- | --- | --- | --- |
| Prispôsobivá | Najvyššia hladina za 24 h mínus rozdiel | Hladina vypnutia | Slabé alebo sezónne studne |
| Pevná | Hladina zapnutia | Hladina vypnutia | Silné studne |
| Plaváky | Horný plavák alebo nastavený čas | Spodný plavák | Studne bez číselného snímača |
| Časová | Po čase oddychu | Po čase čerpania | Studne bez akéhokoľvek snímača hladiny, ktoré plnia nádrž |

Hladina zapnutia je vždy aspoň o *najmenší rozostup* nad hladinou vypnutia. Ak ju slabá studňa nedosiahne, čerpadlo zostane vypnuté so stavom „Studňa sa nezotavila“.

Počas prvých 24 hodín pokrýva najvyššia hladina len čas od inštalácie.

## Režimy čerpania

Pre studne, ktoré plnia nádrž:

- **Šetrný:** zapne, až keď zásoba klesne pod nastavenú hodnotu, a len kým platí voliteľná podmienka (rozvrh, prebytok zo soláru).
- **Bežný:** plní nádrž vždy, keď má studňa dosť vody.
- **Maximum:** zapne, len čo je hladina o najmenší rozostup nad hladinou vypnutia. Cykly sú kratšie, no hladina ostáva nízko a do nízkej studne voda priteká rýchlejšie.

Hladina vypnutia, oddych a ochrany platia v každom režime.

## Ochrany

Čerpadlo sa vypne, keď

- hladina klesne pod hladinu vypnutia, spodný plavák je suchý alebo začne oddych;
- je nádrž plná (čerpadlo, ktoré sa zastaví samo, na to najprv dostane čas);
- neostane dosť snímačov na posúdenie vody;
- je zapnuté, ale voda netečie, pokiaľ nemá vlastnú ochranu proti chodu nasucho;
- snímač hladiny počas čerpania dlho nič nepošle a nie je spodný plavák;
- si snímače nádrže odporujú alebo uplynie najdlhší chod.

Po niekoľkých neúspešných pokusoch sa čerpadlo zablokuje, kým nestlačíte **Zrušiť poruchu**. Ak sa čerpadlo na povel nevypne, zobrazí sa upozornenie v opravách. V stave **Riadi** sa čerpadlo vypne aj pri riadnom vypnutí Home Assistantu a pri opätovnom načítaní integrácie. Výnimkou je čerpadlo pre záhradu s vlastnou ochranou proti chodu nasucho.

Ak to zásuvka alebo relé podporuje, nastavte, aby po výpadku prúdu ostalo **vypnuté**.

## Alarm pri nedostatku vody

Studňa aj nádrž majú vlastný senzor **Málo vody**. Karta vtedy zobrazí vodu červenou a senzor môžete použiť vo vlastných upozorneniach.

- Nádrž spustí alarm, keď je spodný plavák nasucho, keď je prázdna alebo keď zásoba klesne pod hodnotu **Alarm pod** (na začiatku 10 %).
- Studňa ho spustí, keď je spodný plavák nasucho alebo keď sa hladina priblíži k hladine vypnutia (na začiatku na 0,1 m). Slabá studňa, ktorá sa v každom cykle vyčerpá, ho preto môže spustiť zakaždým.
- Ak alarm nechcete, vypnite **Alarm pri nedostatku vody**. Dá sa to pre každé miesto zvlášť.

## Zavlažovače a ventily

Spotrebiče vody vyberiete v sprievodcovi. Ak zapnete **Zatvoriť spotrebiče bez vody**, integrácia ich zatvorí, keď je nádrž desať sekúnd prázdna, a zatvorí ich znova, ak ich medzitým niečo otvorí. Studňa bez nádrže sa považuje za prázdnu pri hladine vypnutia alebo keď je spodný plavák nasucho.

- Ochrana je na začiatku vypnutá a funguje pri každom nastavení **Riadenia**.
- Keď sa voda vráti, nič znova neotvorí.
- Nerobí nič, kým si snímače hladiny odporujú alebo sú nedostupné.

## Závlaha

Ak ste vybrali spotrebiče, integrácia ich vie polievať podľa týždenného plánu. Zapnete ju v zmene konfigurácie v časti **Závlaha** a plán vytvoríte na karte závlahy.

> [!IMPORTANT]
> Najprv vypnite iné rozvrhy pre tie isté ventily. Jeden ventil nesmú ovládať dvaja.

Program má čas začiatku, dni a minúty pre každú zónu. Zóny idú po sebe. Zóny s rovnakým číslom poradia idú naraz.

| Podmienka | Čo sa stane |
| --- | --- |
| Prší | Program sa nespustí |
| Začne pršať | Bežiaci program sa zastaví a zvyšok sa vynechá |
| Snímač vlhkosti pôdy alebo dažďový spínač je zapnutý | Program sa nespustí |
| Do zvoleného počtu hodín sa čaká silný dážď | Program sa nespustí |
| Nádrž alebo studňa je prázdna | Program sa nespustí |
| Voda sa minie | Bežiaci program sa zastaví |

Každá podmienka sa dá vypnúť. Posledné dve patria k sebe.

- Program sa spustí, aj keď zásoba vody možno nevystačí naň celý. Litre sú len odhad a vrt medzitým nádrž dopĺňa. Karta na to upozorní.
- Ak sa voda minie, zóny, ktoré ju nedostali, idú nabudúce ako prvé, takže žiadna neostane dlho suchá.
- Nedostupný snímač alebo predpoveď ničomu nebráni.
- Služba s predpoveďou musí uvádzať množstvo zrážok, nielen pravdepodobnosť.
- Program spustený ručne neberie ohľad na počasie. Zastaví ho až ďalší dážď.
- Ak ventil zatvoríte ručne, integrácia ho v tom programe znova neotvorí. Ventily, ktoré otvoríte sami, nechá tak, ak ich nepoužíva niektorý program.
- Spustenie zmeškané o viac než päť minút sa vynechá.
- Prietok zóny sa integrácia naučí, keď zóna beží sama dlhšie než minútu. Na karte ho môžete aj zadať.
- Integrácia otvára ventily v každom režime **Ovládania**, aj pri voľbe **Len sleduje**, lebo tá sa týka len čerpadiel.

Pri vypnutí Home Assistanta alebo opätovnom načítaní integrácie sa ventily, ktoré otvorila, zatvoria. Po páde sa zatvoria pri ďalšom spustení. Dovtedy ich nič nezatvorí, preto si vo ventile nastavte časový limit, ak ho má.

## Zásoba vody

Zásoba sa počíta z prítoku a odberu, preto treba merať oboje. Spresňujú ju plaváky. Kým sa niektorý z nich neaktivuje, alebo po dlhšom výpadku merania, je hodnota neznáma. S číselným snímačom sa litre berú z hladiny. Ak priteká aj dažďová voda, litre vie určiť len číselný snímač.

## Podpora

- Chyby a nápady: [Issues](https://github.com/zapny-ha/zapny-well/issues)
- Uveďte verziu Home Assistantu aj doplnku a záznam z **Nastavenia → Systém → Záznamy**.

---
<sub>Zapny je nezávislý projekt, nie je spojený s Home Assistant ani Nabu Casa.</sub>
