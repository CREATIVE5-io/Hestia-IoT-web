"""
LoRa device setup utility functions
"""
import binascii
import configparser
import json
import logging
import os
import threading
from datetime import datetime
from time import sleep

from app.models.lora_manager import LoRaConfigManager
from app.models.hestia_operations import hestia
from app.models.hestia_manager import HestiaInfoManager
from app.models.config_manager import ConfigManager

logger = logging.getLogger(__name__)

def dl_callback(data, d_len):
    try:
        logger.info(f'dl_callback: {d_len}, {data}')
        hestia_manager = HestiaInfoManager()
        # Store the downlink message
        hestia_manager.add_downlink_message(data.decode('utf-8') if isinstance(data, bytes) else str(data), d_len)
        # Try to parse the hex data and check for trigger keys
        try:
            dl_data = json.loads(binascii.unhexlify(data).decode('utf-8'))
            logger.info(f'dl_callback data: {dl_data}')

            # Check if message contains 'timeperiods' or 'gpstype' and auto-capture location data
            if isinstance(dl_data, dict) and 'data' in dl_data:
                message_data = dl_data['data']
                if isinstance(message_data, dict):
                    if 'timeperiods' in message_data or 'gpstype' in message_data:
                        logger.info(f"Detected trigger key in message, auto-capturing location data")
                        hestia_manager.auto_capture_from_downlink(dl_data)
        except Exception as parse_error:
            logger.debug(f"Could not parse downlink data as JSON: {parse_error}")
    except Exception as e:
        logger.error(e)

class hestiaInfo(ConfigManager):
    """Class to hold Hestia info data"""
    def __init__(self):
        super().__init__()
        self.hestia_info = {}
        self.lock = threading.Lock()
        self.last_update = None
        self.ntn_dongle = None
        self.running = False
        self.thread = None
        self.hestia_info_file = os.path.join(self.run_dir, 'hestia_info.ini')
        self.hestia_manager = HestiaInfoManager()
        print(f"Hestia info file path: {self.hestia_info_file}")
        try:
            config = self.hestia_manager.read_hestia_info()
            logger.info(f"Hestia Config: {config}")
            ser_interface = config.get('serial_interface', '/dev/ttyUSB0')
            logger.info(f"Using serial interface: {ser_interface}")
            self.ntn_dongle = hestia(port=ser_interface, dl_callback=dl_callback, lock=threading.Lock())  # Assuming lock is needed, using threading.Lock()

            if not self.ntn_dongle.set_passwd:
                validpasswd = self.ntn_dongle.set_password((0,0,0,0))
                # Initialize the dongle
                if not validpasswd:
                    raise ValueError("Failed to initialize dongle")

            logger.info(f"Dongle connected successfully on {ser_interface}")
        except Exception as e:
            logger.error(f"Failed to connect to dongle: {str(e)}")
            self.ntn_dongle = None
            
    def start(self):
        if not self.running:
            self.running = True
            self.thread = threading.Thread(target=self.update_info)
            self.thread.daemon = True
            self.thread.start()

            # Start upload thread if dongle is available
            if self.ntn_dongle:
                self.hestia_manager.start_upload_thread(self.ntn_dongle)
                logger.info("Started upload thread for data transmission")
    
    def stop(self):
        self.running = False
        # Stop upload thread first
        if hasattr(self, 'hestia_manager'):
            self.hestia_manager.stop_upload_thread()
            logger.info("Stopped upload thread")

        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)
        if self.ntn_dongle:
            try:
                # Properly stop the ntn_dongle's background threads
                self.ntn_dongle.stop()
                logger.info("NTN dongle stopped successfully")
            except Exception as e:
                logger.error(f"Error stopping NTN dongle: {e}")
            finally:
                self.ntn_dongle = None

    def write_to_ini(self):
        # Read existing config or create new one
        config = configparser.ConfigParser()
        if os.path.exists(self.hestia_info_file):
            config.read(self.hestia_info_file)

        # Ensure ntn-info section exists
        if 'ntn-info' not in config:
            config['ntn-info'] = {}
        if 'lora-info' not in config:
            config['lora-info'] = {}

        # Update with current NTN info
        config['ntn-info']['imsi'] = self.hestia_info.get('imsi', '')
        network = self.hestia_info.get('network_info', {})
        config['ntn-info']['rsrp'] = str(network.get('rsrp', ''))
        config['ntn-info']['sinr'] = str(network.get('sinr', ''))
        gps = self.hestia_info.get('gps_info', {})
        config['ntn-info']['longitude'] = str(gps.get('longitude', ''))
        config['ntn-info']['latitude'] = str(gps.get('latitude', ''))
        config['ntn-info']['ntn-status'] = str(self.hestia_info.get('module_status', ''))
        config['ntn-info']['srv_mode'] = str(self.hestia_info.get('srv_mode', '2'))
        config['ntn-info']['last-update'] = str(self.hestia_info.get('last-update', ''))
        
        config['lora-info']['devaddr'] = self.hestia_info.get('lora-info', {}).get('devAddr', '')
        config['lora-info']['data'] = self.hestia_info.get('lora-info', {}).get('data', '')
        config['lora-info']['rssi'] = self.hestia_info.get('lora-info', {}).get('rssi', '')
        config['lora-info']['snr'] = self.hestia_info.get('lora-info', {}).get('snr', '')
        config['lora-info']['last-update'] = self.hestia_info.get('lora-info', {}).get('last-update', '')

        # Write to file
        with open(self.hestia_info_file, 'w') as f:
            config.write(f)

    def reconnect_device(self):
        """Attempt to reconnect to the NTN dongle"""
        try:
            logger.info("Attempting to reconnect to NTN dongle...")
            config = self.hestia_manager.read_hestia_info()
            ser_interface = config.get('serial_interface', '/dev/ttyUSB0')

            # Clean up old connection
            if self.ntn_dongle:
                try:
                    self.ntn_dongle.stop()
                except:
                    pass
                self.ntn_dongle = None

            # Create new connection
            self.ntn_dongle = hestia(port=ser_interface, dl_callback=dl_callback, lock=threading.Lock())

            # Initialize with password
            if not self.ntn_dongle.set_passwd:
                validpasswd = self.ntn_dongle.set_password((0, 0, 0, 0))
                if not validpasswd:
                    logger.error("Failed to initialize dongle after reconnection")
                    self.ntn_dongle = None
                    return False

            logger.info(f"Successfully reconnected to dongle on {ser_interface}")
            return True
        except Exception as e:
            logger.error(f"Failed to reconnect to dongle: {str(e)}")
            self.ntn_dongle = None
            return False

    def update_info(self):
        consecutive_failures = 0
        max_failures = 3

        while self.running:
            try:
                if self.ntn_dongle:
                    if not self.ntn_dongle.set_passwd:
                        valid_passwd = self.ntn_dongle.set_password((0, 0, 0, 0))
                        if not valid_passwd:
                            logger.error(f'Failed to reset Password')
                            consecutive_failures += 1
                            if consecutive_failures >= max_failures:
                                logger.warning(f"Too many password failures, attempting reconnection...")
                                if self.reconnect_device():
                                    consecutive_failures = 0
                                    continue
                                else:
                                    sleep(10)
                                    continue
                        else:
                            consecutive_failures = 0
                        sleep(5)
                        continue  # Skip this iteration to allow password reset
                    
                    srv_mode = self.ntn_dongle.get_service_mode()
                    logger.info(f'Service Mode: {srv_mode}')
                    if srv_mode != None:
                        self.hestia_info['srv_mode'] = srv_mode
                    
                    # Check device connectivity first
                    imsi = self.ntn_dongle.imsi()
                    if imsi is None:
                        logger.warning("Failed to read IMSI - device may be disconnected")
                        consecutive_failures += 1
                        if consecutive_failures >= max_failures:
                            logger.warning(f"Too many communication failures, attempting reconnection...")
                            if self.reconnect_device():
                                consecutive_failures = 0
                                continue
                            else:
                                sleep(10)
                                continue
                        else:
                            sleep(5)
                            continue
                    else:
                        consecutive_failures = 0  # Reset on successful communication
                        with self.lock:
                            self.hestia_info['imsi'] = imsi
                        logger.info(f'IMSI: {imsi}')
                    
                    active_mode = self.ntn_dongle.get_active_mode()
                    logger.info(f'Active Mode: {active_mode}')
                    module_status = self.ntn_dongle.module_status()
                    logger.info(f'Module Status: {module_status}')
                    network_info = self.ntn_dongle.get_network_info()
                    logger.info(f'Network Info: {network_info}')
                    gps_info = self.ntn_dongle.get_gps_info()
                    logger.info(f'GPS Info: {gps_info}')
                    
                    with self.lock:
                        self.hestia_info['module_status'] = module_status
                        self.hestia_info['network_info'] = network_info
                        self.hestia_info['gps_info'] = gps_info
                        self.hestia_info['last-update'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                        
                    devices = LoRaConfigManager().get_devices_data()
                    logger.info(f"LoRa Devices: {devices}")
                    if len(devices) > 0:
                        data = self.ntn_dongle.pcie2_cmd('AT+BISGET=?')
                        logger.info(f'{data=}')
                        
                        if data:
                            lora_info = {}
                            data = data.split(',')
                            lora_info['devAddr'] = data[0]
                            lora_info['data'] = data[1]
                            lora_info['rssi'] = data[2]
                            lora_info['snr'] = data[3]
                            lora_info['last-update'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                            with self.lock:
                                self.hestia_info['lora-info'] = lora_info
                            logger.info(f'LoRa Info: {lora_info}')
                    logger.info(f'Updated Hestia Info: {self.hestia_info}')            
                    self.write_to_ini()
                    sleep(5)
                else:
                    # No dongle connected, try to reconnect
                    logger.info("No dongle connected, attempting to connect...")
                    if self.reconnect_device():
                        continue
                    else:
                        sleep(10)  # Wait before retrying connection
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Error during info retrieval: {error_msg}")

                # Check for specific Modbus errors that indicate device disconnection
                if ('Device not configured' in error_msg or
                    'Connection refused' in error_msg or
                    'No such file or directory' in error_msg or
                    'Permission denied' in error_msg or
                    'device reports readiness to read but returned no data' in error_msg):

                    logger.warning(f"Device connection error detected: {error_msg}")
                    consecutive_failures += 1

                    if consecutive_failures >= max_failures:
                        logger.warning(f"Multiple connection failures, attempting reconnection...")
                        if self.reconnect_device():
                            consecutive_failures = 0
                            continue
                        else:
                            sleep(15)  # Longer wait after failed reconnection
                            continue
                    else:
                        sleep(5)  # Short wait before retry
                        continue
                else:
                    # Other errors - just log and wait
                    consecutive_failures += 1
                    sleep(10)  # Wait before retrying
