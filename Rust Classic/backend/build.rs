use std::{env, fs, path::PathBuf};
fn word(b: &mut Vec<u8>, v: u16) {
    b.extend(v.to_le_bytes());
}
fn dword(b: &mut Vec<u8>, v: u32) {
    b.extend(v.to_le_bytes());
}
fn align(b: &mut Vec<u8>) {
    while b.len() % 4 != 0 {
        b.push(0);
    }
}
fn resource(b: &mut Vec<u8>, ty: u16, id: u16, data: &[u8]) {
    dword(b, data.len() as u32);
    dword(b, 32);
    word(b, 0xffff);
    word(b, ty);
    word(b, 0xffff);
    word(b, id);
    dword(b, 0);
    word(b, 0x1030);
    word(b, 0x409);
    dword(b, 0);
    dword(b, 0);
    b.extend(data);
    align(b);
}
fn main() {
    println!("cargo:rerun-if-changed=assets/app.ico");
    if env::var("CARGO_CFG_TARGET_ENV").as_deref() != Ok("msvc") {
        return;
    }
    let ico = fs::read("assets/app.ico").expect("read icon");
    let count = u16::from_le_bytes([ico[4], ico[5]]) as usize;
    let mut res = Vec::new();
    resource(&mut res, 0, 0, &[]);
    let mut group = ico[..6].to_vec();
    for i in 0..count {
        let p = 6 + 16 * i;
        let size = u32::from_le_bytes(ico[p + 8..p + 12].try_into().unwrap()) as usize;
        let offset = u32::from_le_bytes(ico[p + 12..p + 16].try_into().unwrap()) as usize;
        resource(&mut res, 3, (i + 1) as u16, &ico[offset..offset + size]);
        group.extend(&ico[p..p + 12]);
        word(&mut group, (i + 1) as u16);
    }
    resource(&mut res, 14, 1, &group);
    let path = PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("photo-founder.res");
    fs::write(&path, res).expect("write resources");
    println!("cargo:rustc-link-arg-bin=photo-founder={}", path.display());
}
