# Schoolity för Home Assistant

Inofficiell integration som hämtar meddelanden och prognoser ("Når målen") för en elev från [Schoolity](https://www.schoolity.com).

## Installation

### HACS (anpassat repo)
1. HACS → ⋮ → *Custom repositories* → lägg till `https://github.com/johandalsmyr/ha-schoolity`, kategori **Integration**.
2. Installera **Schoolity** och starta om Home Assistant.

### Manuellt
Kopiera `custom_components/schoolity` till `config/custom_components/` och starta om.

## Konfiguration
*Inställningar → Enheter och tjänster → Lägg till integration → Schoolity*. Ange e-post och lösenord. Elev-ID (t.ex. `s1Ab2Cd`) är valfritt – utan det används första eleven på kontot.

## Entiteter
| Entitet | Beskrivning |
|---|---|
| `sensor.…_meddelanden` | Antal meddelanden; de senaste 10 finns som attribut |
| `sensor.…_prognos` | `Når målen`, `Risk i N ämnen` eller `Ingen prognos`; per kurs som attribut |
| `binary_sensor.…_risk_att_inte_na_malen` | På om någon kurs har annan prognos än "Når målen" |

Data hämtas var 30:e minut.

## Händelse
Nya meddelanden skickar händelsen `schoolity_new_message` med `student`, `title`, `author` och `text` – använd den t.ex. för notiser:

```yaml
trigger:
  - platform: event
    event_type: schoolity_new_message
action:
  - service: notify.mobile_app_telefon
    data:
      title: "{{ trigger.event.data.title }}"
      message: "{{ trigger.event.data.text[:200] }}"
```

## Felsökning
Integrationen använder Schoolitys interna GWT-RPC-gränssnitt. När Schoolity släpper en ny version syns `IncompatibleRemoteServiceException` i loggen, och hasharna i `const.py` behöver uppdateras.

Debug-loggning:
```yaml
logger:
  logs:
    custom_components.schoolity: debug
```
Debugloggen innehåller namn, meddelanden och skolans namespace. Rensa bort sådant innan du delar loggen i en issue.

*Inte kopplad till eller godkänd av Schoolity.*
