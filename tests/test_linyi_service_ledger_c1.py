from test_linyi_service_box_cycles import make


def test_no_folding_of_carton_cycles_in_elapsed_bound():
    from experiments.linyi_service.capacity_bound import min_service
    p=make(7)
    col=p['tickets'][1]['units']
    assert len(col)==3
    assert min_service([],p['params'])==2560
    assert min_service(col,p['params'])==2560+7*(8+26+64)
