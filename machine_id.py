import subprocess
import hashlib
import re

def get_machine_id():
    try:
        # Run wmic to get motherboard UUID
        # Example output: "UUID\nXXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX\n\n"
        output = subprocess.check_output('wmic csproduct get uuid', shell=True).decode('utf-8')
        
        # Clean the output
        uuid_str = output.replace('UUID', '').strip()
        
        if not uuid_str or uuid_str == 'FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF':
            # Fallback if wmic csproduct fails
            output = subprocess.check_output('wmic baseboard get serialnumber', shell=True).decode('utf-8')
            uuid_str = output.replace('SerialNumber', '').strip()
            
        # Hash it to ensure a consistent, clean format
        hash_obj = hashlib.md5(uuid_str.encode('utf-8'))
        hex_digest = hash_obj.hexdigest().upper()
        
        # Format as XXXX-XXXX-XXXX-XXXX
        machine_id = f"{hex_digest[:4]}-{hex_digest[4:8]}-{hex_digest[8:12]}-{hex_digest[12:16]}"
        return machine_id
    except Exception as e:
        # Extreme fallback
        return "ERROR-0000-0000-0000"

if __name__ == '__main__':
    print("Your Machine ID:", get_machine_id())
