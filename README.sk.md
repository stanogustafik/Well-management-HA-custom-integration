# Správa studne pre Home Assistant

[English version](README.md)

Integrácia, ktorá rozhoduje, kedy môže bežať čerpadlo v studni, aby slabá studňa nebola preťažená ani nevyužitá. Plní nádrž, chráni čerpadlo a vždy povie, prečo je zapnuté alebo vypnuté.

Funguje s ľubovoľným počtom studní a nádrží. Patrí k nej karta na nástenku [garden-well-ha-lovelace-card](https://github.com/stanogustafik/garden-well-ha-lovelace-card).

> [!WARNING]
> Toto je skorá verzia. Nenahrádza hardvérovú ochranu proti chodu nasucho: ak Home Assistant zlyhá, integrácia čerpadlo nevypne.

## Inštalácia

Potrebuje Home Assistant 2025.7 alebo novší.

1. V HACS otvorte ponuku, zvoľte **Vlastné repozitáre** a pridajte tento repozitár ako **Integráciu**.
2. Nainštalujte **Well Management** a reštartujte Home Assistant.
3. Otvorte **Nastavenia → Zariadenia a služby → Pridať integráciu** a vyberte **Well Management**.
4. Na stránke integrácie pridajte najprv **nádrž** a potom **studňu**.

## Prvé kroky

Nová studňa začína v stave **Len sleduje**. Integrácia všetko vyhodnocuje a ukazuje, čo by urobila, ale čerpadla sa nedotkne.

1. Niekoľko cyklov plnenia sledujte senzor **Stav** a porovnajte ho s tým, čo očakávate.
2. Vypnite staré automatizácie čerpadla. Jeden spínač nesmú riadiť dvaja naraz.
3. Nastavte **Riadenie** na **Riadi**.

## Stratégie

| Stratégia | Zapne | Vypne | Pre koho |
| --- | --- | --- | --- |
| Prispôsobivá | Najvyššia hladina za 24 h mínus rozdiel | Hladina vypnutia | Slabé alebo sezónne studne |
| Pevná | Hladina zapnutia | Hladina vypnutia | Silné studne |
| Časová | Po čase oddychu | Po čase čerpania | Studne bez senzora hladiny |

Hladina zapnutia je vždy aspoň o *najmenší rozostup* nad hladinou vypnutia. Ak ju slabá studňa nedosiahne, čerpadlo zostane vypnuté so stavom „Studňa sa nezotavila“.

Počas prvých 24 hodín pokrýva najvyššia hladina len čas od inštalácie.

## Režimy čerpania

- **Šetrný:** zapne, až keď zásoba klesne pod nastavenú hodnotu, a len kým platí voliteľná podmienka (rozvrh, prebytok zo soláru).
- **Bežný:** plní nádrž vždy, keď má studňa dosť vody.
- **Maximum:** zapne, len čo je hladina o najmenší rozostup nad hladinou vypnutia. Cykly sú kratšie, no hladina ostáva nízko a do nízkej studne voda priteká rýchlejšie.

Hladina vypnutia, oddych a ochrany platia v každom režime.

## Ochrany

Čerpadlo sa vypne, keď

- hladina klesne pod hladinu vypnutia alebo začne oddych;
- je nádrž plná (najprv počká, kým prestane tiecť voda, aby frekvenčný menič zastavil plynulo);
- vypadne senzor hladiny alebo plavák plnej nádrže;
- je zapnuté, ale voda netečie;
- senzor hladiny počas čerpania dlho nič nepošle;
- si plaváky odporujú alebo uplynie najdlhší chod.

Po niekoľkých neúspešných pokusoch sa čerpadlo zablokuje, kým nestlačíte **Zrušiť poruchu**. Ak sa čerpadlo na povel nevypne, zobrazí sa upozornenie v opravách. V stave **Riadi** sa čerpadlo vypne aj pri riadnom vypnutí Home Assistantu a pri opätovnom načítaní integrácie.

Ak to zásuvka alebo relé podporuje, nastavte, aby po výpadku prúdu ostalo **vypnuté**.

## Zásoba vody

Zásoba sa počíta z prítoku a odberu, preto treba merať oboje. Spresňujú ju plaváky plnej a prázdnej nádrže. Kým sa niektorý z nich neaktivuje, alebo po dlhšom výpadku merania, je hodnota neznáma. Plaváky môže nahradiť plynulý senzor hladiny.
