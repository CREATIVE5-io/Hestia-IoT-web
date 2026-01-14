"""
Routes for managing NTN dongle communication and NTN information pages.
"""
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify

from app.models.hestia_manager import HestiaInfoManager
from app.models.hestia_operations import auto_detect_serial_port
from app.utils.hestia_info import hestiaInfo
import serial.tools.list_ports

hestia = Blueprint('hestia', __name__)
_hestia_info_instance = None

@hestia.route('/')
def index():
    """Redirect root URL to HestiaInfo page"""
    return redirect(url_for('hestia.hestia_info_page'))

@hestia.route('/hestia_info', methods=['GET', 'POST'])
def hestia_info_page():
    """Hestia information page"""
    global _hestia_info_instance
    if request.method == 'POST':
        if request.form.get('action') == 'update_serial':
            try:
                serial_interface = request.form.get('serial_interface')
                hestia_manager = HestiaInfoManager()
                hestia_manager.update_serial_interface(serial_interface)
                flash('Serial interface updated successfully.')
            except Exception as e:
                flash(f'Serial interface update failed: {str(e)}')
            return redirect(url_for('hestia.hestia_info_page'))
        elif request.form.get('action') == 'update_apn':
            try:
                apn = request.form.get('apn')
                remote_ip = request.form.get('remote_ip')
                remote_port = request.form.get('remote_port')
                apn_preset = request.form.get('apn_preset', 'custom')
                hestia_manager = HestiaInfoManager()
                
                # Step 1: Always update the ini file first
                hestia_manager.update_apn_config(apn, remote_ip, remote_port, apn_preset)
                
                # Step 2: Stop service if running
                service_was_running = False
                if _hestia_info_instance and _hestia_info_instance.running:
                    service_was_running = True
                    _hestia_info_instance.stop()
                    _hestia_info_instance = None
                    flash("Service stopped for APN configuration")
                
                # Step 3 & 4: Apply configuration to NTN dongle
                config_applied = False
                try:
                    # Create temporary connection to apply config
                    config = hestia_manager.read_hestia_info()
                    ser_interface = config.get('serial_interface', '/dev/ttyUSB0')
                    
                    from app.models.hestia_operations import hestia
                    from app.utils.hestia_info import dl_callback
                    import threading
                    
                    temp_dongle = hestia(port=ser_interface, dl_callback=dl_callback, lock=threading.Lock())
                    
                    # Set password
                    if not temp_dongle.set_passwd:
                        validpasswd = temp_dongle.set_password((0, 0, 0, 0))
                        if not validpasswd:
                            raise ValueError("Failed to set password to NTN dongle")
                        else:
                            if temp_dongle.get_service_mode() != 2:
                                raise ValueError("Dongle not in UDP Service Mode, cannot apply config")
                    
                    # Apply NTN configuration
                    config_applied = temp_dongle.apply_ntn_config(remote_port, apn, remote_ip)
                    
                    # Clean up temporary connection
                    temp_dongle.stop()
                    
                except Exception as dongle_error:
                    flash(f'Failed to apply config to dongle: {str(dongle_error)}')
                    return redirect(url_for('hestia.hestia_info_page'))
                
                # Step 5: Show message to user
                if config_applied:
                    if service_was_running:
                        flash('APN configuration applied successfully. Service was stopped. Please unplug the NTN dongle and plug it back in, then restart the service.')
                    else:
                        flash('APN configuration applied successfully. Please unplug the NTN dongle and plug it back in to apply new settings.')
                else:
                    flash('Failed to apply APN configuration to dongle. Configuration saved to file only.')
                    
            except Exception as e:
                flash(f'APN configuration update failed: {str(e)}')
            return redirect(url_for('hestia.hestia_info_page'))
        elif request.form.get('action') == 'start_hestia_info':
            try:
                if _hestia_info_instance is None:
                    _hestia_info_instance = hestiaInfo()
                _hestia_info_instance.start()
                #flash('Hestia info collection started.')
            except Exception as e:
                flash(f'Service start failed: {str(e)}')
            return redirect(url_for('hestia.hestia_info_page'))
        elif request.form.get('action') == 'stop_hestia_info':
            try:
                if _hestia_info_instance:
                    _hestia_info_instance.stop()
                    _hestia_info_instance = None
                #flash('Hestia info collection stopped.')
            except Exception as e:
                flash(f'Service stop failed: {str(e)}')
            return redirect(url_for('hestia.hestia_info_page'))
        elif request.form.get('action') == 'clear_messages':
            try:
                hestia_manager = HestiaInfoManager()
                hestia_manager.clear_downlink_messages()
                flash('Downlink messages cleared.')
            except Exception as e:
                flash(f'Clear messages failed: {str(e)}')
            return redirect(url_for('hestia.hestia_info_page'))
        elif request.form.get('action') == 'clear_uplink_messages':
            try:
                hestia_manager = HestiaInfoManager()
                # Clear the pending queue file
                import os
                queue_file = os.path.join(hestia_manager.run_dir, 'temp_data_queue.json')
                if os.path.exists(queue_file):
                    os.remove(queue_file)
                flash('Uplink queue cleared.')
            except Exception as e:
                flash(f'Clear uplink queue failed: {str(e)}')
            return redirect(url_for('hestia.hestia_info_page'))
        elif request.form.get('action') == 'capture_data':
            try:
                hestia_manager = HestiaInfoManager()
                result = hestia_manager.capture_location_data()
                if result['success']:
                    flash(f'Location data captured successfully! Total captures: {result["total_captures"]} (saved to {result["filename"]})')
                else:
                    flash(f'Capture failed: {result["error"]}')
            except Exception as e:
                flash(f'Capture data failed: {str(e)}')
            return redirect(url_for('hestia.hestia_info_page'))
    hestia_manager = HestiaInfoManager()
    hestia_info = hestia_manager.read_hestia_info()
    return render_template('hestia_info.html', hestia_info=hestia_info)

@hestia.route('/hestia_info_data', methods=['GET'])
def ntn_info_data():
    """NTN information data API endpoint"""
    hestia_manager = HestiaInfoManager()
    hestia_info = hestia_manager.read_hestia_info()
    file_hash = hestia_manager.get_file_hash()
    return jsonify({
        'hestia_info': hestia_info,
        'hash': file_hash
    })

@hestia.route('/hestia_service_status', methods=['GET'])
def hestia_service_status():
    """API endpoint to check if hestia info service is running"""
    global _hestia_info_instance

    try:
        if _hestia_info_instance is not None:
            # Check the 'running' attribute which is used by hestiaInfo class
            is_running = getattr(_hestia_info_instance, 'running', False)

            if is_running:
                # Additional check: verify the thread is alive
                thread_alive = (hasattr(_hestia_info_instance, 'thread') and
                              _hestia_info_instance.thread and
                              _hestia_info_instance.thread.is_alive())

                if thread_alive:
                    return jsonify({
                        'running': True,
                        'details': 'Service is actively collecting data'
                    })
                else:
                    return jsonify({
                        'running': False,
                        'error': 'Service marked as running but thread not active'
                    })
            else:
                return jsonify({
                    'running': False,
                    'error': 'Service is stopped'
                })
        else:
            return jsonify({
                'running': False,
                'error': 'Service not started'
            })
    except Exception as e:
        return jsonify({
            'running': False,
            'error': f'Error checking service status: {str(e)}'
        })

@hestia.route('/update_apn_preset', methods=['POST'])
def update_apn_preset():
    """API endpoint to update APN preset only (without full APN config update)"""
    try:
        apn_preset = request.json.get('apn_preset', 'custom')
        hestia_manager = HestiaInfoManager()
        
        # Read current config and update only the preset
        import configparser
        import os
        config = configparser.ConfigParser()
        if os.path.exists(hestia_manager.hestia_info_file):
            config.read(hestia_manager.hestia_info_file)
        
        if 'apn-config' not in config:
            config['apn-config'] = {}
        
        config['apn-config']['preset'] = apn_preset
        hestia_manager._save_config(config)
        
        return jsonify({
            'success': True,
            'message': f'APN preset updated to: {apn_preset}'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400

@hestia.route('/get_serial_ports', methods=['GET'])
def get_serial_ports():
    """API endpoint to get available serial ports"""
    try:
        ports = serial.tools.list_ports.comports()
        
        port_list = []
        
        for port in ports:
            port_info = {
                'device': port.device,
                'description': port.description or 'Unknown',
                'hwid': port.hwid or 'Unknown'
            } 
            port_list.append(port_info)
        
        # Add auto-detected port as first option
        auto_port = auto_detect_serial_port()
        
        return jsonify({
            'ports': port_list,
            'auto_detected': auto_port
        })
    except Exception as e:
        return jsonify({
            'ports': [],
            'auto_detected': '/dev/ttyUSB0',
            'error': str(e)
        })
 