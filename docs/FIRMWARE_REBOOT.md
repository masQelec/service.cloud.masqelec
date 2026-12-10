# Reinicio condicionado de KodiELEC

Cloud descarga el paquete y comprueba su integridad antes de colocarlo en el directorio
de actualización de KodiELEC. La transacción conserva una referencia a la publicación
firmada, su secuencia y las huellas de los componentes. Si se reinicia normalmente
con el paquete preparado, Cloud verifica tras el arranque la identidad disponible,
las huellas de KERNEL y SYSTEM y los servicios esenciales.

El diálogo aparece tras cinco minutos de inactividad y una comprobación favorable
de la reproducción, las grabaciones actuales y de los próximos 30 minutos, la
biblioteca, el mantenimiento PVR y la capacidad del sistema para reiniciar.
El temporizador empieza cuando la ventana se presenta. La ventana usa la
confirmación de la piel de Kodi y se ejecuta en un invocador separado del servicio.

Al pulsar **Reiniciar ahora** o al cumplirse los 60 segundos, el servicio vuelve a
adquirir el bloqueo, identifica la misma transacción y comprueba de nuevo la publicación,
el paquete, el espacio y la actividad. El vencimiento exige que siga cumpliéndose la
inactividad. «Más tarde», Retroceso y el cierre del servicio invalidan el diálogo y
conservan el paquete para un arranque normal. La transacción no vuelve a ofrecer el
diálogo después de haberlo presentado. Un cambio de publicación invalida la respuesta
de la ventana anterior.

El estado de bloqueo ocupado se reintenta. Si persiste cinco minutos, el registro
identifica el bloqueo `firmware.lock`. Las descargas interrumpidas y los diarios
existentes siguen el flujo de recuperación de firmware.
