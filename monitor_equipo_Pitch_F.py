# monitor_equipo.py
# Monitor de hardware y calendario de mantenimiento preventivo
# Requiere: Python 3.8 o superior y la librería psutil

import json
import os
import platform
import shutil
import subprocess
import time
# NUEVO: herramientas para la interfaz gráfica y el ejecutable
import sys
import io
import queue
import threading
from contextlib import redirect_stdout
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from datetime import date, datetime, timedelta

import psutil

def bytes_a_gb(valor):
    """Convierte bytes a gigabytes con un decimal."""
    return round(valor / (1024 ** 3), 1)

def titulo(texto):
    """Imprime un encabezado de sección."""
    print()
    print("=" * 60)
    print(texto)
    print("=" * 60)

def info_sistema():
    titulo("SISTEMA")
    print("Sistema operativo :", platform.system(), platform.release())
    print("Nombre del equipo :", platform.node())
    print("Arquitectura      :", platform.machine())

def ejecutar(comando):
    """Ejecuta un comando del sistema y devuelve su salida como texto.
    Si el comando falla o no existe, devuelve una cadena vacía."""
    try:
        resultado = subprocess.run(
            comando, capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            errors="replace"
        )
        return resultado.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""

def nombre_procesador():
    """Obtiene el nombre comercial del procesador según el sistema."""
    sistema = platform.system()
    if sistema == "Linux":
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as archivo:
                for linea in archivo:
                    if linea.startswith("model name"):
                        return linea.split(":", 1)[1].strip()
        except OSError:
            pass
    elif sistema == "Windows":
        texto = ejecutar(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_Processor).Name"])
        if texto:
            return texto
    elif sistema == "Darwin":
        texto = ejecutar(["sysctl", "-n", "machdep.cpu.brand_string"])
        if texto:
            return texto
    return platform.processor() or "No disponible"

def info_procesador():
    titulo("PROCESADOR")
    print("Modelo            :", nombre_procesador())
    print("Núcleos físicos   :", psutil.cpu_count(logical=False))
    print("Núcleos lógicos   :", psutil.cpu_count(logical=True))
    frecuencia = psutil.cpu_freq()
    if frecuencia:
        print("Frecuencia máxima :", round(frecuencia.max), "MHz")

def info_memoria():
    titulo("MEMORIA RAM")
    ram = psutil.virtual_memory()
    swap = psutil.swap_memory()
    print("RAM total         :", bytes_a_gb(ram.total), "GB")
    print("Memoria virtual   :", bytes_a_gb(swap.total), "GB")

def modelos_disco():
    """Devuelve el texto con los modelos de disco, según el sistema."""
    sistema = platform.system()
    if sistema == "Linux":
        return ejecutar(["lsblk", "-d", "-o", "NAME,MODEL,SIZE"])
    if sistema == "Windows":
        return ejecutar(["powershell", "-NoProfile", "-Command",
                         "Get-CimInstance Win32_DiskDrive | "
                         "ForEach-Object { $_.Model }"])
    return ""

def info_discos():
    titulo("ALMACENAMIENTO")
    modelos = modelos_disco()
    if modelos:
        print("Unidades físicas:")
        print(modelos)
        print()
    print("Particiones:")
    for particion in psutil.disk_partitions():
        try:
            uso = psutil.disk_usage(particion.mountpoint)
        except (PermissionError, OSError):
            continue
        print(" ", particion.device, "en", particion.mountpoint)
        print("    Sistema de archivos:", particion.fstype)
        print("    Capacidad:", bytes_a_gb(uso.total), "GB | En uso:",
              uso.percent, "%")

def info_gpu():
    titulo("TARJETA GRÁFICA")
    if shutil.which("nvidia-smi"):
        texto = ejecutar(["nvidia-smi",
                          "--query-gpu=name,memory.total,driver_version",
                          "--format=csv,noheader"])
        if texto:
            print(texto)
            return
    sistema = platform.system()
    texto = ""
    if sistema == "Windows":
        texto = ejecutar(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_VideoController).Name"])
    elif sistema == "Linux":
        for linea in ejecutar(["lspci"]).splitlines():
            if "VGA" in linea or "3D controller" in linea:
                texto += linea + "\n"
    elif sistema == "Darwin":
        for linea in ejecutar(["system_profiler", "SPDisplaysDataType"]).splitlines():
            if "Chipset Model" in linea:
                texto += linea.strip() + "\n"
    print(texto.strip() or "No se pudo identificar la tarjeta gráfica.")

def info_bateria():
    titulo("BATERÍA")
    bateria = None
    if hasattr(psutil, "sensors_battery"):
        try:
            bateria = psutil.sensors_battery()
        except OSError:
            bateria = None  # El sistema puede no exponer este sensor.
    if bateria is None:
        print("No se detectó batería (equipo de escritorio o no disponible).")
        return
    if bateria.power_plugged:
        estado = "conectado a la corriente"
    else:
        estado = "funcionando con batería"
    print("Carga actual      :", round(bateria.percent), "%")
    print("Estado            :", estado)

def mostrar_informacion():
    """Muestra todas las características físicas del equipo."""
    info_sistema()
    info_procesador()
    info_memoria()
    info_discos()
    info_gpu()
    info_bateria()

# Sensores que suelen contener la temperatura del procesador
SENSORES_CPU = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")

def leer_temperatura_cpu():
    """Devuelve la temperatura del procesador en °C, o None si no hay dato."""
    if not hasattr(psutil, "sensors_temperatures"):
        return None  # Windows y macOS no incluyen esta función

    try:
        sensores = psutil.sensors_temperatures()
    except Exception:
        return None
    for nombre in SENSORES_CPU:
        if nombre in sensores:
            valores = [s.current for s in sensores[nombre] if s.current]
            if valores:
                return max(valores)
    return None

def leer_temperatura_gpu():
    """Devuelve la temperatura de la GPU NVIDIA en °C, o None si no hay dato."""
    if not shutil.which("nvidia-smi"):
        return None
    texto = ejecutar(["nvidia-smi", "--query-gpu=temperature.gpu",
                      "--format=csv,noheader,nounits"])
    try:
        return float(texto.splitlines()[0])
    except (ValueError, IndexError):
        return None

def leer_lecturas():
    """Toma una medición de todas las variables que se vigilan."""
    raiz = os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"
    return {
        "cpu_uso": psutil.cpu_percent(interval=1),  # tarda 1 segundo
        "ram_uso": psutil.virtual_memory().percent,
        "disco_uso": psutil.disk_usage(raiz).percent,
        "temp_cpu": leer_temperatura_cpu(),
        "temp_gpu": leer_temperatura_gpu(),
    }

def formato(valor, unidad):
    """Da formato a una lectura; si no existe, muestra N/D."""
    if valor is None:
        return "N/D"
    return f"{valor:.0f}{unidad}"

def mostrar_lecturas(lecturas):
    hora = time.strftime("%H:%M:%S")
    print(f"[{hora}] "
          f"CPU {formato(lecturas['cpu_uso'], '%')} | "
          f"RAM {formato(lecturas['ram_uso'], '%')} | "
          f"Disco {formato(lecturas['disco_uso'], '%')} | "
          f"T.CPU {formato(lecturas['temp_cpu'], ' °C')} | "
          f"T.GPU {formato(lecturas['temp_gpu'], ' °C')}")

# Carpeta donde está este archivo: aquí se guardarán los datos del programa
# MODIFICADO: ruta permanente y con permisos de escritura, también desde el .exe.
CARPETA = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "MonitorEquipo")
os.makedirs(CARPETA, exist_ok=True)
# Si ya existían archivos junto al código, se copian una sola vez.
if not getattr(sys, "frozen", False):
    for nombre in ("alertas.log", "mantenimiento.json"):
        anterior = os.path.join(os.path.dirname(os.path.abspath(__file__)), nombre)
        destino = os.path.join(CARPETA, nombre)
        if os.path.isfile(anterior) and not os.path.exists(destino):
            shutil.copy2(anterior, destino)
ARCHIVO_LOG = os.path.join(CARPETA, "alertas.log")

# Una alerta se activa solo si el valor se mantiene por encima del límite
# durante varias lecturas seguidas (evita avisos por picos momentáneos).

LECTURAS_CONSECUTIVAS = 3

UMBRALES = {
    "temp_cpu":  {"advertencia": 80, "critico": 90},
    "temp_gpu":  {"advertencia": 80, "critico": 90},
    "cpu_uso":   {"advertencia": 90, "critico": 98},
    "ram_uso":   {"advertencia": 85, "critico": 95},
    "disco_uso": {"advertencia": 85, "critico": 95},
}

ETIQUETAS = {
    "temp_cpu": "Temperatura del procesador",
    "temp_gpu": "Temperatura de la tarjeta gráfica",
    "cpu_uso": "Uso del procesador",
    "ram_uso": "Uso de memoria RAM",
    "disco_uso": "Uso del disco",
}

UNIDADES = {
    "temp_cpu": " °C", "temp_gpu": " °C",
    "cpu_uso": "%", "ram_uso": "%", "disco_uso": "%",
}

def evaluar_lecturas(lecturas, contadores):
    """Compara las lecturas con los umbrales.
    Devuelve una lista de alertas: (clave, nivel, valor)."""
    alertas = []
    for clave, limites in UMBRALES.items():
        valor = lecturas.get(clave)
        if valor is None:
            contadores[clave] = 0  # Sin dato se interrumpe la secuencia.
            continue
        if valor >= limites["critico"]:
            nivel = "CRÍTICO"
        elif valor >= limites["advertencia"]:
            nivel = "ADVERTENCIA"
        else:
            contadores[clave] = 0
            continue
        contadores[clave] = contadores.get(clave, 0) + 1
        if contadores[clave] >= LECTURAS_CONSECUTIVAS:
            alertas.append((clave, nivel, valor))
    return alertas

def registrar_alerta(clave, nivel, valor):
    """Guarda la alerta en el archivo alertas.log."""
    marca = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linea = f"{marca} | {nivel} | {ETIQUETAS[clave]} | {valor:.0f}{UNIDADES[clave]}\n"
    with open(ARCHIVO_LOG, "a", encoding="utf-8") as archivo:
        archivo.write(linea)

SEGURIDAD = (
    "Antes de abrir el equipo: apáguelo por completo, desconecte el cable de "
    "corriente, retire la batería si es extraíble y descargue la electricidad "
    "estática tocando una superficie metálica. Si el equipo está en garantía, "
    "abrirlo puede anularla; en ese caso acuda al servicio autorizado."
)

DIAGNOSTICOS = {
    "temp_cpu": {
        "titulo": "Temperatura alta del procesador",
        "causas": [
            "Polvo acumulado en el disipador y en las rejillas de ventilación.",
            "Ventilador del procesador lento, detenido o con ruido anormal.",
            "Pasta térmica seca o deteriorada (común después de 3 a 5 años).",
            "Poca circulación de aire en la caja o portátil sobre superficies "
            "blandas.",
        ],
        "revision": [
            "Con el equipo apagado, abra la tapa y observe si el disipador y las "
            "aspas tienen polvo.",
            "Encienda el equipo y confirme que el ventilador gira libremente al "
            "arrancar.",
            "Escuche ruidos de roce, zumbido o vibración en el ventilador.",
            "En portátiles, verifique que las rejillas de entrada y salida de "
            "aire estén libres.",
        ],
        "reparacion": [
            "Limpiar con aire comprimido, sujetando las aspas para que no giren "
            "en exceso.",
            "Reemplazar el ventilador si no gira bien o hace ruido.",
            "Retirar la pasta vieja con alcohol isopropílico y aplicar pasta "
            "térmica nueva.",
            "Mejorar la ventilación: separar el equipo de paredes o usar una base "
            "elevada.",
        ],
    },
    "temp_gpu": {
        "titulo": "Temperatura alta de la tarjeta gráfica",
        "causas": [
            "Polvo en los ventiladores y en el disipador de la tarjeta.",
            "Ventiladores de la tarjeta desgastados o bloqueados.",
            "Pasta o almohadillas térmicas degradadas.",
            "Flujo de aire insuficiente dentro de la caja.",
        ],
        "revision": [
            "Con el equipo apagado, observe los ventiladores y el disipador de la "
            "tarjeta.",
            "Con carga alta (por ejemplo, un juego), confirme que los "
            "ventiladores giren.",
            "Verifique que la tarjeta esté bien asentada y con los conectores de "
            "energía firmes.",
        ],
        "reparacion": [
            "Limpiar ventiladores y disipador con aire comprimido y una brocha "
            "suave.",
            "Reemplazar los ventiladores de la tarjeta si están dañados.",
            "Cambiar pasta y almohadillas térmicas (se recomienda un técnico; "
            "puede anular la garantía).",
            "Añadir o reubicar ventiladores de la caja para mejorar el flujo de "
            "aire.",
        ],
    },
    "cpu_uso": {
        "titulo": "Uso sostenido y elevado del procesador",

        "causas": [
            "Procesos en segundo plano o software malicioso (causa de software).",
            "Procesador que reduce su velocidad por sobrecalentamiento.",
            "Ventilación deficiente que mantiene la temperatura alta.",
        ],
        "revision": [
            "Abra el Administrador de tareas (Windows) o el comando top (Linux) e "
            "identifique el proceso.",
            "Compare con la temperatura del procesador: si también está alta, "
            "revise el diagnóstico térmico.",
            "Inspeccione físicamente el ventilador y el disipador (ver "
            "temperatura del procesador).",
        ],
        "reparacion": [
            "Cerrar o desinstalar el programa que consume recursos y ejecutar un "
            "análisis antivirus.",
            "Resolver la causa térmica si existe (limpieza, pasta térmica, "
            "ventilador).",
            "Si el equipo ya es insuficiente para su uso, evaluar ampliación o "
            "reemplazo.",
        ],
    },
    "ram_uso": {
        "titulo": "Uso elevado de memoria RAM",
        "causas": [
            "Demasiados programas abiertos o programas con fugas de memoria.",
            "Capacidad de RAM insuficiente para el uso actual.",
            "Módulo de memoria defectuoso (reinicios, pantallazos azules, cierres "
            "inesperados).",
        ],
        "revision": [
            "Apague el equipo, retire los módulos y vuelva a insertarlos hasta "
            "oír el clic.",
            "Limpie los contactos dorados con un paño seco sin pelusa o alcohol "
            "isopropílico.",
            "Pruebe un módulo a la vez para identificar cuál falla.",
            "Ejecute MemTest86 desde una memoria USB, con al menos una pasada "
            "completa.",
        ],
        "reparacion": [
            "Reemplazar el módulo defectuoso por uno compatible.",
            "Ampliar la memoria con módulos de la misma generación (DDR4, DDR5, "
            "etc.).",
            "Cerrar programas innecesarios o reiniciar el equipo si hay fuga de "
            "memoria.",
        ],
    },
    "disco_uso": {
        "titulo": "Disco casi lleno",
        "causas": [
            "Acumulación de archivos, descargas y copias temporales.",
            "En unidades SSD, tener poco espacio libre reduce el rendimiento y la "
            "vida útil.",
        ],
        "revision": [
            "Identifique qué carpetas ocupan más espacio.",
            "Revise el estado SMART con CrystalDiskInfo (Windows) o smartctl -a "
            "/dev/sda (Linux).",

            "En discos mecánicos, escuche clics, golpeteos o zumbidos anormales.",
        ],
        "reparacion": [
            "Liberar espacio y mantener libre al menos el 15 % de la capacidad.",
            "Mover archivos a un disco externo o a otra unidad interna.",
            "Si SMART reporta sectores reasignados o pendientes: respaldar de "
            "inmediato y reemplazar el disco.",
        ],
    },
    "disco_fisico": {
        "titulo": "Sospecha de falla física del disco",
        "causas": [
            "Desgaste normal, golpes, calor excesivo o fuente de poder inestable.",
            "Señales: clics repetitivos, arranque muy lento, archivos corruptos o "
            "congelamientos.",
        ],
        "revision": [
            "Consulte el estado SMART del disco con una herramienta de "
            "diagnóstico.",
            "Verifique que los cables de datos y de energía estén firmes.",
            "Pruebe el disco en otro puerto o en otro equipo.",
        ],
        "reparacion": [
            "Hacer una copia de seguridad inmediata de la información importante.",
            "Reemplazar la unidad y restaurar los datos en el disco nuevo.",
            "No abrir un disco mecánico: si hay datos críticos, acudir a un "
            "servicio de recuperación.",
        ],
    },
    "bateria": {
        "titulo": "Batería envejecida o hinchada",
        "causas": [
            "Ciclos de carga agotados por el uso.",
            "Calor sostenido o uso de un cargador inadecuado.",
        ],
        "revision": [
            "Con el equipo apagado, observe si la tapa inferior se abomba o el "
            "panel táctil se levanta.",
            "Verifique si el equipo no apoya plano sobre la mesa o si hay olor "
            "químico.",
            "Compare la autonomía actual con la que tenía cuando era nuevo.",
        ],
        "reparacion": [
            "Si está hinchada: dejar de usar y de cargar el equipo de inmediato.",
            "Reemplazar la batería por una original o una compatible certificada.",
            "Entregar la batería usada en un punto de recolección autorizado; no "
            "desecharla con la basura común.",
        ],
    },
}

def imprimir_lista(encabezado, elementos):
    print()
    print(encabezado)
    for elemento in elementos:
        print("  -", elemento)

def mostrar_diagnostico(clave):
    """Muestra causas, revisión física y reparación para un problema."""
    datos = DIAGNOSTICOS[clave]
    titulo("DIAGNÓSTICO: " + datos["titulo"])
    imprimir_lista("Posibles causas:", datos["causas"])
    imprimir_lista("Cómo revisarlo físicamente:", datos["revision"])
    imprimir_lista("Cómo se repara:", datos["reparacion"])
    print()
    print("PRECAUCIÓN:", SEGURIDAD)

def consultar_diagnosticos():
    """Permite consultar manualmente la guía de diagnóstico."""
    claves = list(DIAGNOSTICOS)
    titulo("GUÍA DE DIAGNÓSTICO Y REPARACIÓN")
    for numero, clave in enumerate(claves, start=1):
        print(f"{numero}. {DIAGNOSTICOS[clave]['titulo']}")
    opcion = input("Elija un número (Enter para volver): ").strip()
    if opcion.isdigit() and 1 <= int(opcion) <= len(claves):
        mostrar_diagnostico(claves[int(opcion) - 1])
    else:
        print("Volviendo al menú principal.")

def monitorear():
    print("Monitoreo en tiempo real. Presione Ctrl+C para volver al menú.")
    contadores = {}       # lecturas consecutivas fuera de rango, por variable
    mostradas = set()     # alertas cuyo diagnóstico ya se mostró
    try:
        while True:
            lecturas = leer_lecturas()
            mostrar_lecturas(lecturas)
            alertas = evaluar_lecturas(lecturas, contadores)
            for clave, nivel, valor in alertas:
                print(f"   >>> {nivel}: {ETIQUETAS[clave]} = "
                      f"{valor:.0f}{UNIDADES[clave]}")
                if (clave, nivel) not in mostradas:
                    mostradas.add((clave, nivel))
                    registrar_alerta(clave, nivel, valor)
                    mostrar_diagnostico(clave)
            # Si una alerta desapareció, se volverá a explicar si regresa
            activas = {(clave, nivel) for clave, nivel, _ in alertas}
            mostradas &= activas
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nMonitoreo detenido.")

ARCHIVO_CALENDARIO = os.path.join(CARPETA, "mantenimiento.json")

# Plan base: qué revisar físicamente y cada cuántos días
PLAN_BASE = [
    {
        "dispositivo": "Ventiladores y rejillas",
        "frecuencia_dias": 90,
        "accion": ("Retirar el polvo con aire comprimido y verificar que giren sin "
                   "ruido."),
    },
    {

        "dispositivo": "Disipador y pasta térmica (CPU)",
        "frecuencia_dias": 1095,
        "accion": ("Revisar el estado de la pasta térmica y reemplazarla si está "
                   "seca."),
    },
    {
        "dispositivo": "Tarjeta gráfica",
        "frecuencia_dias": 180,
        "accion": ("Limpiar ventiladores y disipador; verificar fijación y "
                   "conectores."),
    },
    {
        "dispositivo": "Disco duro / SSD",
        "frecuencia_dias": 30,
        "accion": ("Revisar estado SMART y espacio libre; escuchar ruidos "
                   "anormales."),
    },
    {
        "dispositivo": "Memoria RAM",
        "frecuencia_dias": 365,
        "accion": ("Reasentar módulos, limpiar contactos y ejecutar una prueba de "
                   "memoria."),
    },
    {
        "dispositivo": "Fuente de poder y cargador",
        "frecuencia_dias": 180,
        "accion": ("Inspeccionar cables y conectores; descartar calor, olor a "
                   "quemado o ruido."),
    },
    {
        "dispositivo": "Batería (portátiles)",
        "frecuencia_dias": 90,
        "accion": "Verificar que no esté hinchada y comparar la autonomía.",
    },
    {
        "dispositivo": "Puertos y conectores",
        "frecuencia_dias": 180,
        "accion": "Revisar conectores flojos, suciedad u oxidación.",
    },
    {
        "dispositivo": "Copia de seguridad",
        "frecuencia_dias": 30,
        "accion": "Confirmar que el respaldo se realizó y que se puede restaurar.",
    },
]

def guardar_calendario(tareas):
    with open(ARCHIVO_CALENDARIO, "w", encoding="utf-8") as archivo:
        json.dump(tareas, archivo, indent=2, ensure_ascii=False)

def cargar_calendario():
    """Lee el calendario; si no existe, lo crea a partir del plan base."""
    if os.path.exists(ARCHIVO_CALENDARIO):
        with open(ARCHIVO_CALENDARIO, encoding="utf-8") as archivo:
            return json.load(archivo)
    tareas = []

    for base in PLAN_BASE:
        tarea = dict(base)
        tarea["ultima_revision"] = None
        tareas.append(tarea)
    guardar_calendario(tareas)
    return tareas

def proxima_fecha(tarea):
    """Fecha de la próxima revisión, o None si nunca se ha registrado una."""
    if tarea["ultima_revision"] is None:
        return None
    ultima = date.fromisoformat(tarea["ultima_revision"])
    return ultima + timedelta(days=tarea["frecuencia_dias"])

def estado_tarea(tarea):
    proxima = proxima_fecha(tarea)
    if proxima is None:
        return "PENDIENTE"
    dias_restantes = (proxima - date.today()).days
    if dias_restantes < 0:
        return "VENCIDA"
    if dias_restantes <= 7:
        return "PRÓXIMA"
    return "AL DÍA"

def mostrar_calendario(tareas):
    titulo("CALENDARIO DE MANTENIMIENTO PREVENTIVO")
    print(f"{'N°':<3} {'Dispositivo':<34} {'Cada (días)':>11}  "
          f"{'Próxima':<10}  Estado")
    print("-" * 74)
    for numero, tarea in enumerate(tareas, start=1):
        proxima = proxima_fecha(tarea)
        texto_fecha = str(proxima) if proxima else "-"
        print(f"{numero:<3} {tarea['dispositivo']:<34} "
              f"{tarea['frecuencia_dias']:>11}  {texto_fecha:<10}  "
              f"{estado_tarea(tarea)}")
    atencion = [t for t in tareas if estado_tarea(t) != "AL DÍA"]
    if atencion:
        print()
        print("Revisiones que requieren atención:")
        for tarea in atencion:
            print(f"  - {tarea['dispositivo']}: {tarea['accion']}")

def registrar_revision(tareas):
    opcion = input("Número de la revisión realizada (Enter para cancelar): ").strip()
    if not (opcion.isdigit() and 1 <= int(opcion) <= len(tareas)):
        print("No se registró ningún cambio.")
        return
    tarea = tareas[int(opcion) - 1]
    tarea["ultima_revision"] = date.today().isoformat()
    guardar_calendario(tareas)
    print("Revisión registrada:", tarea["dispositivo"])
    print("Próxima revisión   :", proxima_fecha(tarea))

def menu_calendario():
    tareas = cargar_calendario()
    while True:
        mostrar_calendario(tareas)
        print()
        print("1. Registrar una revisión realizada")
        print("2. Volver al menú principal")
        opcion = input("Seleccione una opción: ").strip()
        if opcion == "1":
            registrar_revision(tareas)
        elif opcion == "2":
            break
        else:
            print("Opción no válida.")

def resumen_calendario():
    """Aviso breve en el menú principal."""
    tareas = cargar_calendario()
    pendientes = [t for t in tareas if estado_tarea(t) in ("PENDIENTE", "VENCIDA")]
    if pendientes:
        print(f"Aviso: {len(pendientes)} revisión(es) de mantenimiento "
              "requieren atención.")

def menu_principal():
    while True:
        titulo("MONITOR DE EQUIPO - MENÚ PRINCIPAL")
        resumen_calendario()
        print("1. Características físicas del equipo")
        print("2. Monitoreo en tiempo real")
        print("3. Guía de diagnóstico y reparación")
        print("4. Calendario de mantenimiento preventivo")
        print("5. Salir")
        opcion = input("Seleccione una opción: ").strip()
        if opcion == "1":
            mostrar_informacion()
        elif opcion == "2":
            monitorear()
        elif opcion == "3":
            consultar_diagnosticos()
        elif opcion == "4":
            menu_calendario()
        elif opcion == "5":
            print("Programa finalizado.")
            break
        else:
            print("Opción no válida. Intente de nuevo.")

# ==============================================================
# NUEVA: INTERFAZ GRÁFICA (GUI) CON TKINTER
# Se treae la lógica original de hardware, alertas y calendario se reutiliza.
# ==============================================================
INTERVALO_MS = 1000  # Pausa entre mediciones (la medición CPU tarda 1 s).
COLOR_FONDO = "#afceec"
COLOR_TITULO = "#43098f"


class AplicacionMonitor:
    """Organiza las ventanas, los botones y los eventos del monitor."""

    def __init__(self, ventana):
        self.ventana = ventana
        ventana.title("Proyecto Pitch Monitoreo de equipos | Mantenimiento preventivo")
        ventana.geometry("1050x720")
        ventana.minsize(800, 600)
        ventana.configure(bg=COLOR_FONDO)
        self.activo = False
        self.simulacion = False
        self.ocupado = False
        self.sesion = 0
        self.contadores = {}
        self.mostradas = set()
        self.resultados = queue.Queue()
        self.tareas = cargar_calendario()
        estilo = ttk.Style()
        estilo.theme_use("clam")
        estilo.configure("TFrame", background=COLOR_FONDO)
        estilo.configure("TLabel", background=COLOR_FONDO, font=("Segoe UI", 10))
        estilo.configure("TButton", padding=7)
        estilo.configure("TNotebook.Tab", padding=(15, 10))
        estilo.configure("Treeview", rowheight=28)
        tk.Label(ventana, text="MONITOR DE EQUIPOS", bg=COLOR_TITULO,
                 fg="white", font=("Segoe UI", 22, "bold"), pady=16).pack(fill="x")
        tk.Label(ventana, text="Proyecto Pitch Arquitectura y mantenimiento de computadores",
                 bg=COLOR_TITULO, fg="white", font=("Segoe UI", 11), pady=5).pack(fill="x")
        self.pestanas = ttk.Notebook(ventana)
        self.pestanas.pack(fill="both", expand=True, padx=16, pady=12)
        self.crear_hardware()
        self.crear_monitoreo()
        self.crear_diagnosticos()
        self.crear_calendario()
        self.crear_historial()
        self.estado_general = tk.StringVar(value="Listo | Datos guardados localmente")
        ttk.Label(ventana, textvariable=self.estado_general).pack(anchor="w", padx=18, pady=(0, 10))
        ventana.after(100, self.revisar_resultados)
        ventana.protocol("WM_DELETE_WINDOW", self.cerrar)

    def pestana(self, nombre):
        marco = ttk.Frame(self.pestanas, padding=12)
        self.pestanas.add(marco, text=nombre)
        return marco

    def caja_texto(self, padre, alto=12):
        caja = scrolledtext.ScrolledText(padre, height=alto, wrap="word",
                                        font=("Segoe UI", 11), padx=10, pady=10)
        caja.pack(fill="both", expand=True, pady=6)
        caja.configure(state="disabled")
        return caja

    def escribir(self, caja, texto, agregar=False):
        caja.configure(state="normal")
        if not agregar:
            caja.delete("1.0", "end")
        caja.insert("end", texto)
        caja.see("end" if agregar else "1.0")
        caja.configure(state="disabled")

    # 1. Características físicas: reutiliza mostrar_informacion().
    def crear_hardware(self):
        marco = self.pestana("Hardware")
        self.boton_hardware = ttk.Button(marco, text="Consultar hardware", command=self.consultar_hardware)
        self.boton_hardware.pack(anchor="w")
        self.texto_hardware = self.caja_texto(marco)
        self.escribir(self.texto_hardware, "Presiona Consultar hardware para leer los componentes reales de este equipo.")

    def consultar_hardware(self):
        self.boton_hardware.configure(state="disabled")
        self.escribir(self.texto_hardware, "Consultando componentes...")
        self.trabajo("hardware", self.capturar_hardware)

    def capturar_hardware(self):
        # Las funciones originales usan print; se captura el texto sin reescribirlas.
        salida = io.StringIO()
        with redirect_stdout(salida):
            mostrar_informacion()
        return salida.getvalue()

    # 2. Monitoreo: muestra valores, barras y alertas de la lógica original.
    def crear_monitoreo(self):
        marco = self.pestana("Monitoreo")
        botones = ttk.Frame(marco)
        botones.pack(fill="x")
        ttk.Button(botones, text="Iniciar monitoreo real", command=lambda: self.iniciar(False)).pack(side="left", padx=3)
        ttk.Button(botones, text="Detener", command=self.detener).pack(side="left", padx=3)
        ttk.Button(botones, text="Demostrar alerta (simulación)", command=lambda: self.iniciar(True)).pack(side="left", padx=3)
        self.modo = tk.StringVar(value="Monitoreo detenido")
        ttk.Label(marco, textvariable=self.modo).pack(anchor="w", pady=8)
        panel = ttk.Frame(marco)
        panel.pack(fill="x")
        self.valores = {}
        self.barras = {}
        self.estados = {}
        for fila, clave in enumerate(("cpu_uso", "ram_uso", "disco_uso", "temp_cpu", "temp_gpu")):
            ttk.Label(panel, text=ETIQUETAS[clave], width=32).grid(row=fila, column=0, sticky="w", pady=5)
            self.valores[clave] = ttk.Label(panel, text="N/D", width=10)
            self.valores[clave].grid(row=fila, column=1)
            self.barras[clave] = ttk.Progressbar(panel, maximum=100)
            self.barras[clave].grid(row=fila, column=2, sticky="ew", padx=8)
            self.estados[clave] = ttk.Label(panel, text="Sin lectura", width=24)
            self.estados[clave].grid(row=fila, column=3, sticky="w")
        panel.columnconfigure(2, weight=1)
        ttk.Label(marco, text="Alertas y recomendaciones (temperaturas N/D si no hay sensor compatible)").pack(anchor="w", pady=(8, 0))
        self.texto_alertas = self.caja_texto(marco, 8)

    def iniciar(self, simulacion=False):
        # Una nueva sesión reinicia contadores y descarta resultados anteriores.
        self.sesion += 1
        self.activo = True
        self.simulacion = simulacion
        self.contadores = {}
        self.mostradas = set()
        self.escribir(self.texto_alertas, "SIMULACIÓN: datos ficticios; no se guardan en el historial real.\n" if simulacion else "Monitoreo real iniciado.\n")
        self.modo.set("SIMULACIÓN - no son datos reales" if simulacion else "MONITOREO REAL - leyendo el equipo")
        for clave in self.valores:
            self.valores[clave].configure(text="N/D")
            self.barras[clave]["value"] = 0
            self.estados[clave].configure(text="Sin lectura", foreground="#46566a")
        self.medir(self.sesion)

    def detener(self):
        self.activo = False
        self.sesion += 1
        self.modo.set("Monitoreo detenido (última lectura conservada)" + (" | SIMULACIÓN" if self.simulacion else ""))

    def medir(self, sesion):
        if not self.activo or sesion != self.sesion:
            return
        if self.ocupado:
            self.ventana.after(100, lambda: self.medir(sesion))
            return
        self.ocupado = True
        if self.simulacion:
            # Valores deliberadamente ficticios para demostrar las tres lecturas.
            funcion = lambda: {"cpu_uso": 99, "ram_uso": 45, "disco_uso": 60,
                               "temp_cpu": None, "temp_gpu": None}
        else:
            funcion = leer_lecturas
        self.trabajo("lecturas", funcion, sesion)

    def actualizar_lecturas(self, lecturas):
        alertas = evaluar_lecturas(lecturas, self.contadores)
        activas = {(clave, nivel) for clave, nivel, valor in alertas}
        for clave, valor in lecturas.items():
            self.valores[clave].configure(text=formato(valor, UNIDADES[clave]))
            self.barras[clave]["value"] = 0 if valor is None else min(100, max(0, valor))
            nivel = next((n for c, n in activas if c == clave), None)
            if valor is None:
                texto, color = "No disponible", "#46566a"
            elif nivel == "CRÍTICO":
                texto, color = "CRÍTICO", "#b42318"
            elif nivel == "ADVERTENCIA":
                texto, color = "ADVERTENCIA", "#9a5800"
            elif self.contadores.get(clave, 0):
                texto = f"Verificando {self.contadores[clave]}/{LECTURAS_CONSECUTIVAS}"
                color = "#9a5800"
            else:
                texto, color = "Normal", "#167445"
            self.estados[clave].configure(text=texto, foreground=color)
        for clave, nivel, valor in alertas:
            if (clave, nivel) not in self.mostradas:
                if not self.simulacion:
                    try:
                        registrar_alerta(clave, nivel, valor)
                    except OSError as error:
                        self.escribir(self.texto_alertas, f"No se pudo guardar alerta: {error}\n", True)
                prefijo = "[SIMULACIÓN] " if self.simulacion else ""
                mensaje = f"\n{prefijo}{datetime.now():%H:%M:%S} | {nivel}: {ETIQUETAS[clave]} = {formato(valor, UNIDADES[clave])}\n"
                self.escribir(self.texto_alertas, mensaje + self.texto_diagnostico(clave) + "\n", True)
        self.mostradas = activas
        if self.simulacion and alertas:
            self.detener()
            self.modo.set("SIMULACIÓN FINALIZADA - alerta demostrada, sin guardar datos ficticios")
        self.estado_general.set("Última lectura: " + time.strftime("%H:%M:%S"))

    # 3. Diagnósticos: reutiliza el diccionario DIAGNOSTICOS.
    def crear_diagnosticos(self):
        marco = self.pestana("Guia de posibles diagnósticos")
        self.claves = list(DIAGNOSTICOS)
        self.selector = ttk.Combobox(marco, state="readonly", values=[DIAGNOSTICOS[c]["titulo"] for c in self.claves])
        self.selector.pack(fill="x", pady=4)
        self.selector.current(0)
        ttk.Button(marco, text="Ver diagnóstico", command=self.ver_diagnostico).pack(anchor="w")
        self.texto_guia = self.caja_texto(marco)
        self.selector.bind("<<ComboboxSelected>>", lambda evento: self.ver_diagnostico())
        self.ver_diagnostico()

    def texto_diagnostico(self, clave):
        datos = DIAGNOSTICOS[clave]
        texto = datos["titulo"] + "\n"
        for encabezado, campo in (("Posibles causas", "causas"), ("Cómo revisarlo", "revision"), ("Cómo se repara", "reparacion")):
            texto += "\n" + encabezado + ":\n" + "\n".join("• " + elemento for elemento in datos[campo]) + "\n"
        return texto + "\nPRECAUCIÓN: " + SEGURIDAD + "\nSon causas posibles, no una confirmación de falla física.\n"

    def ver_diagnostico(self):
        self.escribir(self.texto_guia, self.texto_diagnostico(self.claves[self.selector.current()]))

    # 4. Calendario: misma lista, fechas y archivo JSON del código original.
    def crear_calendario(self):
        marco = self.pestana("Mantenimiento")
        columnas = ("equipo", "dias", "ultima", "proxima", "estado")
        self.tabla = ttk.Treeview(marco, columns=columnas, show="headings", selectmode="browse", height=9)
        for columna, titulo_col, ancho in zip(columnas, ("Componente", "Cada (días)", "Última revisión", "Próxima revisión", "Estado"), (270, 90, 120, 120, 100)):
            self.tabla.heading(columna, text=titulo_col)
            self.tabla.column(columna, width=ancho, minwidth=65, anchor="w" if columna == "equipo" else "center")
        self.tabla.pack(fill="both", expand=True)
        self.tabla.tag_configure("PENDIENTE", foreground="#9a5800")
        self.tabla.tag_configure("VENCIDA", foreground="#b42318")
        self.tabla.tag_configure("AL DÍA", foreground="#167445")
        botones = ttk.Frame(marco)
        botones.pack(fill="x", pady=8)
        ttk.Button(botones, text="Registrar revisión realizada", command=self.registrar_revision_gui).pack(side="left")
        ttk.Button(botones, text="Actualizar calendario", command=self.actualizar_calendario).pack(side="left", padx=8)
        self.resumen = ttk.Label(marco, text="")
        self.resumen.pack(anchor="w")
        self.texto_accion = self.caja_texto(marco, 4)
        self.tabla.bind("<<TreeviewSelect>>", self.ver_accion)
        self.actualizar_calendario()

    def actualizar_calendario(self):
        self.tabla.delete(*self.tabla.get_children())
        for i, tarea in enumerate(self.tareas):
            estado = estado_tarea(tarea)
            self.tabla.insert("", "end", iid=str(i), values=(tarea["dispositivo"], tarea["frecuencia_dias"], tarea["ultima_revision"] or "-", proxima_fecha(tarea) or "-", estado), tags=(estado,))
        pendientes = sum(estado_tarea(t) in ("PENDIENTE", "VENCIDA") for t in self.tareas)
        self.resumen.configure(text=f"Revisiones pendientes o vencidas: {pendientes}")
        self.escribir(self.texto_accion, "Selecciona un componente para consultar su actividad de mantenimiento.")

    def ver_accion(self, evento=None):
        seleccion = self.tabla.selection()
        if seleccion:
            tarea = self.tareas[int(seleccion[0])]
            self.escribir(self.texto_accion, tarea["dispositivo"] + "\n" + tarea["accion"])

    def registrar_revision_gui(self):
        seleccion = self.tabla.selection()
        if not seleccion:
            messagebox.showwarning("Mantenimiento", "Selecciona un componente de la tabla.")
            return
        tarea = self.tareas[int(seleccion[0])]
        if not messagebox.askyesno("Confirmar revisión", f"¿Realizaste realmente la revisión de {tarea['dispositivo']} hoy?"):
            return
        anterior = tarea["ultima_revision"]
        tarea["ultima_revision"] = date.today().isoformat()
        try:
            guardar_calendario(self.tareas)
        except OSError as error:
            tarea["ultima_revision"] = anterior
            messagebox.showerror("Error al guardar", str(error))
            return
        self.actualizar_calendario()
        messagebox.showinfo("Revisión registrada", f"Próxima revisión: {proxima_fecha(tarea)}")

    # 5. Historial: permite leer el archivo de alertas sin abrir la terminal.
    def crear_historial(self):
        marco = self.pestana("Historial")
        ttk.Button(marco, text="Actualizar historial", command=self.ver_historial).pack(anchor="w")
        ttk.Label(marco, text="Solo alertas reales; las simulaciones no se guardan.").pack(anchor="w", pady=5)
        self.texto_historial = self.caja_texto(marco)
        self.ver_historial()

    def ver_historial(self):
        try:
            with open(ARCHIVO_LOG, encoding="utf-8") as archivo:
                texto = archivo.read() or "No hay alertas registradas."
        except FileNotFoundError:
            texto = "No hay alertas registradas."
        except OSError as error:
            texto = str(error)
        self.escribir(self.texto_historial, texto)

    # Un hilo secundario evita bloquear la ventana mientras se lee el hardware.
    def trabajo(self, tipo, funcion, sesion=None):
        def ejecutar_trabajo():
            try:
                self.resultados.put((tipo, sesion, funcion(), None))
            except Exception as error:
                self.resultados.put((tipo, sesion, None, str(error)))
        threading.Thread(target=ejecutar_trabajo, daemon=True).start()

    def revisar_resultados(self):
        # Tkinter solo se actualiza desde el hilo principal.
        while True:
            try:
                tipo, sesion, resultado, error = self.resultados.get_nowait()
            except queue.Empty:
                break
            if tipo == "hardware":
                self.boton_hardware.configure(state="normal")
                self.escribir(self.texto_hardware, "Error: " + error if error else resultado)
            elif tipo == "lecturas":
                self.ocupado = False
                if self.activo and sesion == self.sesion:
                    if error:
                        self.detener()
                        self.escribir(self.texto_alertas, "Error de lectura: " + error, True)
                    else:
                        self.actualizar_lecturas(resultado)
                        if self.activo:
                            self.ventana.after(INTERVALO_MS, lambda s=sesion: self.medir(s))
        self.ventana.after(100, self.revisar_resultados)

    def cerrar(self):
        self.detener()
        self.ventana.destroy()


def iniciar_interfaz():
    ventana = tk.Tk()
    try:
        AplicacionMonitor(ventana)
    except (OSError, ValueError, KeyError, TypeError) as error:
        messagebox.showerror("No se pudo iniciar", str(error), parent=ventana)
        ventana.destroy()
        return
    ventana.mainloop()


# MODIFICADO: se inicia la interfaz; el menú antiguo sigue disponible.
if __name__ == "__main__":
    if "--consola" in sys.argv and not getattr(sys, "frozen", False):
        menu_principal()
    else:
        iniciar_interfaz()
