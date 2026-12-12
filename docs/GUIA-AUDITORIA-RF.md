# Guía de auditoría RF con el Panel PC RF

Uso legítimo: redes y dispositivos propios, o de un cliente con
autorización escrita que defina alcance, ventana de tiempo y qué
pruebas activas están permitidas. Sin ese papel, solo reconocimiento
pasivo de tu propio entorno.

## Fase 0 · Alcance y preparación

1. Autorización firmada: sitio, bandas, redes (SSID/BSSID), ventana,
   pruebas activas permitidas y contacto de emergencia.
2. Equipo: HP 205 con el panel (`git pull`), dongle RTL2832U calibrado
   (menú 35, tras 10 min encendido), antena y posición anotadas.
3. Regla de medición: misma ganancia, antena y punto en cada sesión;
   si algo cambia, se anota o la comparación no vale.

## Fase 1 · Línea base pasiva (sin transmitir)

Objetivo: el entorno «normal» del sitio.

1. Registro del entorno completo en 3 horarios (mañana/tarde/noche):
   perfil `entorno_rf` o registro del kit.
2. Frecuencias del entorno (menú 34 / tecla `f`) y ocupación por
   servicio (visual 5): qué bandas viven y cuánto.
3. Dispositivos inalámbricos (menú 39, 2–5 min): sensores, mandos y
   alarmas ISM 433/868/915 que el cliente quizá no inventarió.
4. Escáner WiFi y mapa de canales: APs propios, vecinos, canales
   saturados, posibles rogue AP (mismo SSID, BSSID desconocido).
5. Gemelo digital (menú 42): línea base guardada en
   `capturas/gemelo-entorno.json`; mapa de señales (menú 41) como
   foto del entorno para el reporte.

Salida de fase: inventario RF + línea base + mapa HTML.

## Fase 2 · Monitoreo y detección

1. Vigilancia de deauth durante la ventana: tramas de
   desautenticación contra la red auditada = posible ataque en curso.
2. Live 3D (menú 43 / tecla `g`) en la banda de interés con registro
   continuo (`capturas/live3d-registro.csv`) y localhost 3D (menú 44)
   para verlo con identificadores.
3. Repetir el registro y correr el gemelo (menú 42): anomalías =
   señal nueva, subida ≥12 dB o desaparición. Cada anomalía se
   investiga y se anota con hora.

Salida de fase: bitácora de eventos con evidencia CSV.

## Fase 3 · Pruebas activas (solo si el alcance las permite)

Cada prueba: objetivo, red propia/del cliente, ventana corta y
restauración al terminar.

1. Handshake/PMKID de la red auditada para evaluar fortaleza de la
   clave (captura dirigida con aviso).
2. WPS: verificar si el router lo expone; si está activo, hallazgo.
3. Evil Portal/Karma en laboratorio aislado: ¿los dispositivos del
   cliente se asocian a un AP falso con su SSID?
4. Beacon/probe flood breve: resiliencia de los clientes ante ruido
   de gestión; medir impacto y detener.
5. NFC (menú 40): inventario de tags del sitio leídos con el
   teléfono; tags sin control = hallazgo físico.

Prohibido siempre: deauth o portal contra redes de terceros,
interceptar comunicaciones ajenas, decodificar telefonía celular,
transmitir en bandas licenciadas sin licencia.

## Fase 4 · Evidencia y reporte

1. Informe de sesión del panel + mapa de señales HTML + gemelo JSON.
2. CSV adjuntos: registro del entorno, dispositivos, live3d.
3. Hallazgos ordenados por severidad, cada uno con: qué se observó,
   evidencia (archivo y hora), impacto y recomendación.
4. Recomendaciones típicas: apagar WPS, clave WiFi larga, canal menos
   saturado, retirar sensores ISM no inventariados, segmentar IoT,
   monitoreo periódico con la línea base del gemelo.

## Checklist rápido

- [ ] Autorización y alcance por escrito
- [ ] PPM calibrado, antena y punto anotados
- [ ] 3 registros en distintos horarios
- [ ] Dispositivos RTL inventariados
- [ ] Escáner WiFi sin rogue AP sin explicar
- [ ] Gemelo generado y anomalías revisadas
- [ ] Pruebas activas solo las autorizadas, con restauración
- [ ] Reporte con evidencia CSV/HTML/JSON adjunta
